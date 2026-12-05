"""The web API and UI server (standard library only). Put it behind an HTTPS reverse proxy.

Static UI in newsedit_core/ui, JSON API under /api, live progress over Server-Sent Events.
Security: sessions in an HttpOnly SameSite=Strict cookie, Origin / Sec-Fetch-Site checks on every change,
strict CSP, rate limits in SQLite, forwarded headers trusted only from configured proxies, clips only
from configured folders, and the playout folder, cache and work folders are never chosen by the client.
"""
from __future__ import annotations

import ipaddress
import json
import math
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import intake
from .auth import Auth, AuthError, Session, SupabaseClient
from .config import ProjectConfig
from .jobs import ACTIVE, JobError, JobStore, Runner, RunnerConfig
from .plan import PlanError, parse_keep_ranges
from .sync import SyncError
from .syncreview import MAX_LAG_SECONDS, window_peaks
from .timebase import FrameRate

UI_DIR = Path(__file__).parent / "ui"
UI_FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/waveform.js": ("waveform.js", "text/javascript; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8")}
COOKIE = "ne_session"
LOOPBACK = ("127.0.0.1", "localhost", "::1")
MEDIA_EXT = {".mp4", ".mov", ".mxf", ".mkv", ".avi", ".mpg", ".mpeg", ".m4v", ".mts", ".m2ts", ".mp3", ".wav"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,80}$")
MAX_BODY = 64 * 1024
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


@dataclass
class WebConfig:
    host: str = "127.0.0.1"
    port: int = 8080
    db: str = "./newsedit.db"
    cache: str = "./cache"
    work: str = "./work"
    output_root: str = "./out"
    dest: str = ""                      # playout folder. Only the server decides this.
    staging: str = "./staging"
    media_roots: list = field(default_factory=list)       # clips may only come from here
    trusted_proxies: list = field(default_factory=list)   # IPs or CIDRs whose X-Forwarded-* headers are believed
    allowed_origins: list = field(default_factory=list)   # extra Origins allowed besides the Host itself
    supabase_url: str = ""
    supabase_anon_key: str = ""
    cached_login_days: float = 7.0
    session_hours: float = 12.0
    breakglass_user: str = ""
    breakglass_hash: str = ""           # from: python -m newsedit_core auth hash-password
    secure_cookies: str = "auto"        # auto (HTTPS seen via a trusted proxy), always or never
    workers: int = 1
    retry_delay: float = 30.0
    max_streams_per_user: int = 5
    smart_render: bool = False          # copy untouched whole GOPs instead of re-encoding (server decision only)
    xdcam_delivery: bool = False        # deliver XDCAM HD422 MXF instead of mp4 (server decision only)
    xdcam_audio_mode: str = "pcr"       # default when the editor does not choose: "pcr" stereo L/R, "mcr" one mono mix
    story_names: bool = False           # name stories DDMMYY_SLUG_HHMM like V3 (the typed name becomes the slug)
    event_name: str = "NEWS AUTO"       # Final Cut Pro event the timelines are made in
    timeline_dir: str = ""              # where FCPXML timelines are written (default: <output_root>/timelines)
    stage_dir: str = ""                 # QC watch: the editor exports finished programmes here (empty = no QC watch)
    qc_watch: bool = False              # QC watch on at start (an admin can switch it in the screen)
    qc_poll_seconds: float = 3.0
    # --- V4, from V3: running on a Mac without a reverse proxy ------------------------------------------------------
    https: bool = False                 # serve HTTPS itself with a self-signed certificate (made once in cert_dir)
    cert_dir: str = "./certs"
    behind_proxy: bool = False          # plain HTTP on the network is allowed only if a TLS-terminating proxy is in front
    local_open: bool = False            # one editor, this Mac: no sign-in. Allowed only on 127.0.0.1 / localhost / ::1
    scan_clips: bool = True             # list the media folders' clips in the screen (turn off when a media folder is huge)
    open_role: str = "admin"            # the role that local_open gives (the person at the machine)

    def __post_init__(self):
        self.dest = intake.norm_folder(self.dest) if self.dest else self.dest
        self.stage_dir = intake.norm_folder(self.stage_dir) if self.stage_dir else self.stage_dir
        self.media_roots = [intake.norm_folder(r) for r in self.media_roots]
        if self.open_role not in ("admin", "editor"):
            raise ValueError("open_role must be admin or editor")
        if self.local_open and self.host not in LOOPBACK:
            raise ValueError("local_open (no sign-in) is only allowed with host 127.0.0.1, localhost or ::1")

    @classmethod
    def from_file(cls, path) -> "WebConfig":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        bad = set(d) - set(cls.__dataclass_fields__)
        if bad:
            raise ValueError(f"unknown setting(s) in {path}: {', '.join(sorted(bad))}")
        return cls(**d)


def _nets(items):
    return [ipaddress.ip_network(i, strict=False) for i in items]


def inside(path: Path, roots) -> bool:
    """True if `path` (symlinks resolved) is inside one of `roots`."""
    try:
        p = Path(path).resolve()
    except OSError:
        return False
    for r in roots:
        try:
            p.relative_to(Path(r).resolve())
            return True
        except ValueError:
            continue
    return False


SETTING_DEFAULTS = {"shot_min": 3, "shot_max": 4, "buffer_seconds": 10, "quality_filter": True, "dup_filter": True,
                    "qc_tolerance_seconds": 3, "qc_watch": False}
CUT_KEYS = ("shot_min", "shot_max", "buffer_seconds", "quality_filter", "dup_filter")


def validate_settings(d: dict) -> dict:
    """The editable settings, checked. Folders are NOT here: they come from the server config only."""
    out = {}
    for k, v in d.items():
        if k not in SETTING_DEFAULTS:
            raise AuthError(f"unknown setting {k!r}", 400)
        want = SETTING_DEFAULTS[k]
        if isinstance(want, bool):
            if not isinstance(v, bool):
                raise AuthError(f"{k} must be true or false", 400)
        else:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise AuthError(f"{k} must be a number", 400)
            v = int(v)
        out[k] = v
    ranges = {"shot_min": (1, 30), "shot_max": (1, 60), "buffer_seconds": (0, 300), "qc_tolerance_seconds": (0, 60)}
    for k, (lo, hi) in ranges.items():
        if k in out and not lo <= out[k] <= hi:
            raise AuthError(f"{k} must be {lo} to {hi}", 400)
    return out


class App:
    def __init__(self, cfg: WebConfig, store: JobStore, auth: Auth, runner: Runner | None = None):
        self.cfg, self.store, self.auth, self.runner = cfg, store, auth, runner
        self.watcher = None
        if cfg.stage_dir and cfg.dest:
            from .config import XDCAMProfile
            from .stagewatch import StageWatcher
            self.watcher = StageWatcher(Path(cfg.stage_dir), cfg.dest, cfg.staging, store.planned_for,
                                        xdcam=XDCAMProfile() if cfg.xdcam_delivery else None)
            self.apply_settings()
        self.proxies = _nets(cfg.trusted_proxies)
        self.streams: dict[str, int] = {}
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.ui = {k: (UI_DIR / f).read_bytes() for k, (f, _) in UI_FILES.items() if (UI_DIR / f).is_file()}

    def settings(self) -> dict:
        d = dict(SETTING_DEFAULTS)
        d["qc_watch"] = self.cfg.qc_watch
        d.update(self.store.get_settings())
        return d

    def cut_settings(self) -> dict:
        d = self.settings()
        return {k: d[k] for k in CUT_KEYS}

    def apply_settings(self) -> None:
        if self.watcher is not None:
            d = self.settings()
            self.watcher.enabled = bool(d["qc_watch"])
            self.watcher.tolerance_seconds = float(d["qc_tolerance_seconds"])

    def timeline_dir(self) -> Path:
        return Path(self.cfg.timeline_dir or Path(self.cfg.output_root) / "timelines")

    def start_watcher(self) -> None:
        if self.watcher is not None:
            threading.Thread(target=self.watcher.run, args=(self.stop, self.cfg.qc_poll_seconds), daemon=True,
                             name="qc-watch").start()

    def visible_jobs(self, s: Session, limit: int = 40, everyone: bool = False) -> list[dict]:
        ids = self.auth.owned_ids(None if (everyone and s.role == "admin") else s.email, limit)
        out = []
        for i in ids:
            j = self.store.get(i)
            if j:
                out.append(self.view(j))
        return out

    def view(self, j: dict) -> dict:
        p, r = j.get("payload") or {}, j.get("result") or {}
        return {"id": j["id"], "kind": j["kind"], "state": j["state"], "progress": j["progress"], "error": j["error"],
                "attempts": j["attempts"], "created": j["created"], "finished": j["finished"],
                "user": self.auth.owner(j["id"]), "name": p.get("name"), "title": p.get("title"),
                "message": r.get("message"), "timeline": r.get("timeline")}


def make_handler(app: App):
    cfg = app.cfg

    class Handler(BaseHTTPRequestHandler):
        server_version = "NewsEditPro"
        sys_version = ""

        def log_message(self, *a):
            pass

        # --- request facts ------------------------------------------------------
        def peer_trusted(self) -> bool:
            try:
                ip = ipaddress.ip_address(self.client_address[0])
            except ValueError:
                return False
            return any(ip in n for n in app.proxies)

        def client_ip(self) -> str:
            peer = self.client_address[0]
            if not self.peer_trusted():
                return peer
            hops = [h.strip() for h in self.headers.get("X-Forwarded-For", "").split(",") if h.strip()]
            for h in reversed(hops):                      # nearest first; skip our own proxies
                try:
                    ip = ipaddress.ip_address(h)
                except ValueError:
                    return peer
                if not any(ip in n for n in app.proxies):
                    return h
            return hops[0] if hops else peer

        def setup(self):
            ctx = getattr(self.server, "ssl_ctx", None)
            if ctx is not None:                           # the handshake runs here, in the request's own thread, never in accept()
                self.request.settimeout(15)
                self.request = ctx.wrap_socket(self.request, server_side=True)
            super().setup()

        def finish(self):
            try:
                super().finish()
            finally:
                if getattr(self.server, "ssl_ctx", None) is not None:
                    try:
                        self.request.close()                  # the wrapped socket replaced the one the server would close
                    except OSError:
                        pass

        def is_https(self) -> bool:
            return getattr(self.server, "ssl_ctx", None) is not None or (
                self.peer_trusted() and self.headers.get("X-Forwarded-Proto", "").lower() == "https")

        def host_is_local(self) -> bool:
            """DNS-rebinding guard for local_open: a page on another site must not be able to talk to this server."""
            h = self.headers.get("Host", "").strip().lower()
            name = h[1:h.index("]")] if h.startswith("[") and "]" in h else h.rsplit(":", 1)[0] if h.count(":") == 1 else h
            return name in LOOPBACK

        def token(self) -> str | None:
            c = SimpleCookie()
            try:
                c.load(self.headers.get("Cookie", ""))
            except Exception:
                return None
            return c[COOKIE].value if COOKIE in c else None

        def user(self) -> Session | None:
            if cfg.local_open:
                return Session("", "local", cfg.open_role, "open", time.time() + 3600)
            return app.auth.session(self.token())

        # --- responses ----------------------------------------------------------
        def _headers(self, ctype: str, length: int | None, cache: str = "no-store", extra=()):
            self.send_header("Content-Type", ctype)
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            if self.is_https() or cfg.secure_cookies == "always":
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()

        def send_json(self, data, status: int = 200, extra=()):
            body = json.dumps(data, default=str).encode()
            self.send_response(status)
            self._headers("application/json", len(body), extra=extra)
            self.wfile.write(body)

        def fail(self, status: int, msg: str):
            self.send_json({"error": msg}, status)

        def cookie_header(self, token: str, max_age: int) -> tuple[str, str]:
            secure = cfg.secure_cookies == "always" or (cfg.secure_cookies == "auto" and self.is_https())
            return ("Set-Cookie", f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"
                    + ("; Secure" if secure else ""))

        # --- guards -------------------------------------------------------------
        def same_origin(self) -> bool:
            site = self.headers.get("Sec-Fetch-Site")
            if site is not None and site not in ("same-origin", "none"):
                return False
            origin = self.headers.get("Origin")
            if origin is None:
                return site is not None                    # browsers always send one of the two on a change
            host = self.headers.get("Host", "")
            return origin in {f"http://{host}", f"https://{host}", *cfg.allowed_origins}

        def body(self) -> dict:
            if "application/json" not in self.headers.get("Content-Type", ""):
                raise AuthError("send JSON", 415)
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise AuthError("request too large", 413)
            try:
                d = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                raise AuthError("bad JSON", 400) from None
            if not isinstance(d, dict):
                raise AuthError("expected a JSON object", 400)
            return d

        # --- routing ------------------------------------------------------------
        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def route(self, method: str):
            try:
                path = urlsplit(self.path).path
                if cfg.local_open and not self.host_is_local():
                    return self.fail(403, "this server answers to localhost only")
                if method == "GET" and path in UI_FILES and path in app.ui:
                    self.send_response(200)
                    self._headers(UI_FILES[path][1], len(app.ui[path]), cache="no-cache")
                    self.wfile.write(app.ui[path])
                    return
                if method == "GET" and path == "/favicon.ico":          # browsers ask for it on every first visit: answer quietly
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "max-age=86400")
                    self.end_headers()
                    return
                if not path.startswith("/api/"):
                    return self.fail(404, "not found")
                if method != "GET" and not self.same_origin():
                    return self.fail(403, "cross-site request refused")
                self.api(method, path)
            except AuthError as e:
                self.fail(e.status, str(e))
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                try:
                    self.fail(500, "internal error")
                except OSError:
                    pass
                raise

        def need_user(self) -> Session:
            s = self.user()
            if s is None:
                raise AuthError("sign in first", 401)
            return s

        def api(self, method: str, path: str):
            q = parse_qs(urlsplit(self.path).query)
            if method == "GET" and path == "/api/health":
                h = app.runner.health() if app.runner else {"ok": True}
                return self.send_json({"ok": bool(h["ok"])}, 200 if h["ok"] else 503)
            if method == "POST" and path == "/api/login":
                d = self.body()
                s = app.auth.login(str(d.get("email", "")), str(d.get("password", "")), self.client_ip())
                return self.send_json({"email": s.email, "role": s.role, "kind": s.kind, "xdcam": cfg.xdcam_delivery},
                                      extra=[self.cookie_header(s.token, int(s.expires - time.time()))])
            if method == "POST" and path == "/api/logout":
                s = self.user()
                app.auth.logout(self.token())
                if s:
                    app.auth.audit(s.email, "logout", "", self.client_ip())
                return self.send_json({"ok": True}, extra=[self.cookie_header("", 0)])
            s = self.need_user()
            if method == "GET" and path == "/api/me":
                return self.send_json({"email": s.email, "role": s.role, "kind": s.kind,
                                       "fps": str(ProjectConfig().fps), "xdcam": cfg.xdcam_delivery,
                                       "open": cfg.local_open, "local_machine": self.client_ip() in ("127.0.0.1", "::1"),
                                       "story_names": cfg.story_names})
            if method == "GET" and path == "/api/settings":
                return self.send_json({"settings": app.settings(), "can_edit": s.role == "admin",
                                       "qc_available": app.watcher is not None})
            if method == "POST" and path == "/api/settings":
                if s.role != "admin":
                    raise AuthError("only an admin can change settings", 403)
                new = validate_settings(self.body())
                have = {**app.settings(), **new}
                if have["shot_max"] < have["shot_min"]:
                    raise AuthError("the longest piece cannot be shorter than the shortest", 400)
                if new.get("qc_watch") and app.watcher is None:
                    raise AuthError("QC watch needs stage_dir and the playout folder in the server config", 400)
                app.store.set_settings(new)
                app.apply_settings()
                app.auth.audit(s.email, "settings", ", ".join(f"{k}={v}" for k, v in sorted(new.items())), self.client_ip())
                return self.send_json({"settings": app.settings()})
            if method == "GET" and path == "/api/qc":
                w = app.watcher
                return self.send_json({"available": w is not None, "manual": w is not None, "enabled": bool(w and w.enabled),
                                       "stage_dir": cfg.stage_dir if w else "", "files": self.stage_files() if w else [],
                                       "events": [e.to_dict() for e in w.events] if w else []})
            if method == "POST" and path == "/api/qc/file":
                w = app.watcher
                if w is None:
                    raise AuthError("QC needs stage_dir and the playout folder in the server config", 400)
                if app.auth.limited(f"qc:{s.email}", 20, 60):
                    raise AuthError("too many QC requests, slow down", 429)
                raw = self.body().get("file")
                if not isinstance(raw, str) or not raw.strip():
                    raise AuthError("file must be a path", 400)
                from .stagewatch import EXTENSIONS
                got = intake.verify_paths([raw], [*cfg.media_roots, cfg.stage_dir], inside, set(EXTENSIONS))[0]
                if not got["ok"]:
                    raise AuthError("QC takes an .mxf, .mov or .mp4 file inside the QC stage folder or a media folder", 400)
                w.check_file_async(got["path"])
                app.auth.audit(s.email, "qc file", got["name"], self.client_ip())
                return self.send_json({"started": got["name"]}, 202)
            m = re.fullmatch(r"/api/timelines/([A-Za-z0-9][A-Za-z0-9 _.\-]{0,120}\.fcpxml)/open", unquote(path))
            if method == "POST" and m:
                if self.client_ip() not in ("127.0.0.1", "::1"):
                    raise AuthError("Final Cut Pro opens on the server's own Mac: use this from the server Mac", 403)
                f = app.timeline_dir() / m.group(1)
                if not f.is_file():
                    raise AuthError("no such timeline", 404)
                if not intake.open_file(f):
                    raise AuthError("Final Cut Pro can be opened only on the Mac running the server", 409)
                app.auth.audit(s.email, "open in Final Cut Pro", f.name, self.client_ip())
                return self.send_json({"opened": f.name})
            if method == "GET" and path.startswith("/api/timelines/"):
                name = unquote(path[len("/api/timelines/"):])
                if not re.match(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,120}\.fcpxml$", name):
                    raise AuthError("no such timeline", 404)
                f = app.timeline_dir() / name
                if not f.is_file():
                    raise AuthError("no such timeline", 404)
                data = f.read_bytes()
                self.send_response(200)
                self._headers("application/xml", len(data), extra=[("Content-Disposition", f'attachment; filename="{name}"')])
                self.wfile.write(data)
                return
            if method == "GET" and path == "/api/clips":
                return self.send_json({"clips": self.list_clips()})
            if method == "POST" and path == "/api/resolve":
                names = self.body().get("names")
                if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                    raise AuthError("names must be a list of file names", 400)
                return self.send_json({"resolved": intake.resolve_names(names, cfg.media_roots, inside, MEDIA_EXT)})
            if method == "POST" and path == "/api/verify":
                paths = self.body().get("paths")
                if not isinstance(paths, list) or not all(isinstance(n, str) for n in paths):
                    raise AuthError("paths must be a list of file paths", 400)
                return self.send_json({"verified": intake.verify_paths(paths, cfg.media_roots, inside, MEDIA_EXT)})
            if method == "POST" and path == "/api/pick":
                if self.client_ip() not in ("127.0.0.1", "::1"):
                    raise AuthError("the file chooser opens on the server's own screen: use it from the server Mac", 403)
                got = intake.verify_paths(intake.pick_files(), cfg.media_roots, inside, MEDIA_EXT)
                return self.send_json({"clips": [c for c in got if c["ok"]], "refused": [c["name"] for c in got if not c["ok"]]})
            if method == "GET" and path == "/api/jobs":
                return self.send_json({"jobs": app.visible_jobs(s, everyone=q.get("all") == ["1"])})
            if method == "GET" and path == "/api/history":
                return self.send_json({"jobs": app.visible_jobs(s, 200, everyone=True)})
            if method == "GET" and path == "/api/stream":
                return self.stream(s)
            if method == "POST" and path == "/api/jobs":
                return self.submit(s)
            m = re.fullmatch(r"/api/jobs/(\d+)/wave", path)
            if m and method == "GET":
                return self.wave(s, int(m.group(1)), q)
            if method == "POST" and path == "/api/auto":
                return self.submit_auto(s)
            if method == "POST" and path == "/api/sync":
                return self.submit_sync(s)
            m = re.fullmatch(r"/api/jobs/(\d+)(/cancel)?", path)
            if m:
                jid = int(m.group(1))
                owner = app.auth.owner(jid)
                if owner is None or (owner != s.email and s.role != "admin"):
                    raise AuthError("no such job", 404)
                if method == "GET" and not m.group(2):
                    j = app.store.get(jid)
                    ev = [{"ts": e["ts"], "event": e["event"], "detail": e["detail"]} for e in app.store.events(jid)]
                    extra = {"sync": (j.get("result") or {}).get("sync")} if j["kind"] == "sync" else \
                        {"plan": (j.get("result") or {}).get("plan")} if j["kind"] == "autoplan" else {}
                    return self.send_json({**app.view(j), **extra, "events": ev})
                if method == "POST" and m.group(2):
                    try:
                        state = app.store.request_cancel(jid)
                    except JobError as e:
                        raise AuthError(str(e), 409) from None
                    app.auth.audit(s.email, "job cancel", str(jid), self.client_ip())
                    return self.send_json({"state": state})
            if method == "POST" and path == "/api/feedback":
                return self.feedback(s)
            if method == "GET" and path == "/api/feedback/summary":
                if s.role != "admin":
                    raise AuthError("admins only", 403)
                return self.send_json({"feedback": app.auth.feedback_summary()})
            if method == "GET" and path == "/api/audit":
                if s.role != "admin":
                    raise AuthError("admins only", 403)
                return self.send_json({"audit": app.auth.audit_log()})
            self.fail(404, "not found")

        # --- features -----------------------------------------------------------
        def stage_files(self) -> list[dict]:
            """Finished exports sitting in the QC stage folder (at most 50), for the "QC one file now" list."""
            from .stagewatch import EXTENSIONS
            d, out = Path(cfg.stage_dir), []
            try:
                for f in sorted(d.iterdir()):
                    if f.is_file() and not f.name.startswith(".") and f.suffix.lower() in EXTENSIONS:
                        out.append({"path": str(f), "name": f.name, "size": f.stat().st_size})
            except OSError:
                return []
            return out[:50]

        def list_clips(self) -> list[dict]:
            """Media files found in the media folders (at most 500, and at most ~3 s of looking, so a huge share cannot stall the screen).
            With scan_clips false (a Mac with its whole home folder as a media folder) nothing is listed: clips come in by drop, paste or the chooser."""
            if not cfg.scan_clips:
                return []
            import os
            out, deadline = [], time.monotonic() + 3.0
            for root in cfg.media_roots:
                if not Path(root).is_dir():
                    continue
                for dirpath, dirs, files in os.walk(root):
                    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not d.endswith(".app"))
                    for f in sorted(files):
                        p = Path(dirpath) / f
                        if p.suffix.lower() in MEDIA_EXT and not f.startswith(".") and p.is_file() and inside(p, cfg.media_roots):
                            out.append({"path": str(p), "name": p.name, "size": p.stat().st_size})
                            if len(out) >= 500:
                                return out
                    if time.monotonic() > deadline:
                        return out
            return out

        def submit(self, s: Session):
            if app.auth.limited(f"submit:{s.email}", 30, 60):
                raise AuthError("too many jobs submitted, slow down", 429)
            d = self.body()
            clip = Path(str(d.get("clip", "")))
            if not str(d.get("clip", "")) or not inside(clip, cfg.media_roots) or not clip.is_file():
                raise AuthError("that clip is not in a media folder", 400)
            keep, cut = str(d.get("keep") or "").strip(), str(d.get("cut") or "").strip()
            if bool(keep) == bool(cut) or max(len(keep), len(cut)) > 2000:
                raise AuthError("give either the parts to keep or the parts to cut", 400)
            try:
                parse_keep_ranges(keep or cut, FrameRate(ProjectConfig().fps))
            except PlanError as e:
                raise AuthError(str(e), 400) from None
            name = str(d.get("name") or clip.stem).strip()
            name = name[:-4] if name.lower().endswith((".mp4", ".mxf")) else name
            if not NAME_RE.match(name):
                raise AuthError("name may use letters, numbers, space, dot, dash and underscore", 400)
            title = str(d.get("title") or name)[:120]
            audio, lag_ms = self.sound_fields(d)
            payload, ext = self.base_payload(s, d, name, title)
            payload.update({"clip": str(clip.resolve()), "keep": keep, "cut": cut})
            if audio is not None:
                payload["audio"], payload["audio_lag_ms"] = str(audio.resolve()), lag_ms
            jid = app.store.submit("edit", payload)
            app.auth.record_job(jid, s.email, f"{name}.{ext}")
            app.auth.audit(s.email, "job submit", f"{jid} {name}.{ext} from {clip.name}"
                           + (f" to {payload['xdcam']['audio_mode'].upper()}" if cfg.xdcam_delivery else "")
                           + (f" with sound from {audio.name} at {lag_ms:+.1f} ms" if audio is not None else ""),
                           self.client_ip())
            self.send_json({"id": jid}, 201)

        def base_payload(self, s: Session, d: dict, name: str, title: str):
            """The delivery half every job shares: where it renders, where it lands, in what format."""
            if not cfg.dest:
                raise AuthError("the playout folder is not configured", 503)
            ext = "mxf" if cfg.xdcam_delivery else "mp4"
            payload = {"title": title, "name": f"{name}.{ext}",
                       "out": str(Path(cfg.output_root) / uuid.uuid4().hex[:8] / f"{name}.mp4"),
                       "cache": cfg.cache, "dest": cfg.dest, "staging": cfg.staging, "user": s.email}
            if cfg.smart_render:
                payload["render"] = {"smart": True}
            if cfg.xdcam_delivery:
                mode = str(d.get("destination") or cfg.xdcam_audio_mode).lower()      # the editor says where it goes next
                if mode not in ("pcr", "mcr"):
                    raise AuthError("destination must be pcr (stereo) or mcr (mono)", 400)
                payload["xdcam"] = {"audio_mode": mode}
            return payload, ext

        def clip_paths(self, raw, lo: int, hi: int, what: str) -> list[Path]:
            if not isinstance(raw, list) or not lo <= len(raw) <= hi:
                raise AuthError(f"choose {lo} to {hi} {what}" if lo != hi else f"choose {lo} {what}", 400)
            out = []
            for x in raw:
                p = Path(str(x))
                if not str(x) or not inside(p, cfg.media_roots) or not p.is_file():
                    raise AuthError("a chosen clip is not in a media folder", 400)
                out.append(p)
            if len({str(p.resolve()) for p in out}) != len(out):
                raise AuthError("the same clip is chosen twice", 400)
            return out

        def feedback(self, s: Session):
            """An editor's verdicts (accept or reject) on pieces of a plan. The confidence and the reason are read from the stored plan,
            never from the browser, so the numbers cannot be made up by a request."""
            if app.auth.limited(f"feedback:{s.email}", 300, 60):
                raise AuthError("too many verdicts, slow down", 429)
            d = self.body()
            jid = d.get("job_id")
            if not isinstance(jid, int) or isinstance(jid, bool):
                raise AuthError("job_id must be a number", 400)
            owner = app.auth.owner(jid)
            if owner is None or (owner != s.email and s.role != "admin"):
                raise AuthError("no such job", 404)
            j = app.store.get(jid)
            plan = (j.get("result") or {}).get("plan") if j and j.get("kind") == "autoplan" else None
            if not plan:
                raise AuthError("this job has no plan to give a verdict on", 409)
            items = {it["piece"]: it for it in plan.get("items") or []}
            votes = d.get("pieces")
            if not isinstance(votes, list) or not 1 <= len(votes) <= 200:
                raise AuthError("pieces must be a list of 1 to 200 verdicts", 400)
            checked = []
            for v in votes:
                piece = v.get("piece") if isinstance(v, dict) else None
                verdict = v.get("verdict") if isinstance(v, dict) else None
                if isinstance(piece, bool) or not isinstance(piece, int) or piece not in items or verdict not in ("accept", "reject"):
                    raise AuthError("each verdict needs a piece number from the plan and accept or reject", 400)
                checked.append((piece, verdict, str(v.get("note") or "")[:300]))
            mode = str((j.get("payload") or {}).get("mode") or plan.get("mode") or "")
            for piece, verdict, note in checked:
                it = items[piece]
                app.auth.feedback_add(s.email, jid, mode, piece, verdict, it.get("confidence"), bool(it.get("review")),
                                      it.get("reason") or "", note)
            app.auth.audit(s.email, "feedback", f"job {jid}: {len(checked)} verdict(s)", self.client_ip())
            return self.send_json({"saved": len(checked)})

        def submit_auto(self, s: Session):
            """Automatic cuts of several clips: auto shots, one block, story order, or interview (multicam)."""
            from .autocut import MODES, keeps_from_items, parse_duration, source_ids
            from .interview import parse_pattern
            if app.auth.limited(f"submit:{s.email}", 30, 60):
                raise AuthError("too many jobs submitted, slow down", 429)
            d = self.body()
            mode = str(d.get("mode") or "")
            if mode not in (*MODES, "interview"):
                raise AuthError("mode must be auto, block, story_order or interview", 400)
            paths = self.clip_paths(d.get("clips"), 2 if mode == "interview" else 1, 8 if mode == "interview" else 20,
                                    "camera clips" if mode == "interview" else "clips")
            fr = FrameRate(ProjectConfig().fps)
            secs = None
            if d.get("dur") not in (None, ""):
                secs = parse_duration(d.get("dur"))
                if not secs or not 1 <= secs <= 3600:
                    raise AuthError("length must be 1 second to 1 hour (for example 50 or 1:30)", 400)
            if mode in ("auto", "story_order") and secs is None:
                raise AuthError("give the length to cut to", 400)
            name = str(d.get("name") or paths[0].stem).strip()
            name = name[:-4] if name.lower().endswith((".mp4", ".mxf")) else name
            if not NAME_RE.match(name):
                raise AuthError("name may use letters, numbers, space, dot, dash and underscore", 400)
            if cfg.story_names:
                from .naming import story_name
                name = story_name(name)
            output = str(d.get("output") or "render")
            if output not in ("render", "timeline", "plan"):
                raise AuthError("output must be render, timeline or plan", 400)
            title = str(d.get("title") or name)[:120]
            if output == "plan":
                payload, ext = {"title": title, "name": f"{name} (plan)", "cache": cfg.cache, "user": s.email}, "plan"
            elif output == "timeline":
                payload, ext = {"title": title, "name": f"{name}.fcpxml", "cache": cfg.cache, "user": s.email,
                                "timeline_dir": str(app.timeline_dir()), "event": cfg.event_name,
                                "ref_layer": bool(d.get("ref_layer"))}, "fcpxml"
            else:
                payload, ext = self.base_payload(s, d, name, title)
            if output != "plan":
                payload["story"] = name                  # a plan preview must not register a planned length for the name
            payload["cut"] = app.cut_settings()
            payload["clips"] = [str(p.resolve()) for p in paths]
            payload["mode"] = mode
            if mode == "interview":
                kind = "interview"
                wide = d.get("wide", 0)
                if isinstance(wide, bool) or not isinstance(wide, int) or not 0 <= wide < len(paths):
                    raise AuthError("choose which camera is the wide shot", 400)
                pattern = str(d.get("pattern") or "").strip()[:200]
                try:
                    parse_pattern(pattern, [f"c{i}" for i in range(len(paths))], "w")
                except PlanError as e:
                    raise AuthError(str(e), 400) from None
                wide_every, wide_len = d.get("wide_every") or 0, d.get("wide_len") or 4
                for v, what in ((wide_every, "wide every"), (wide_len, "wide length")):
                    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 600:
                        raise AuthError(f"{what} must be a number of seconds (0 to 600)", 400)
                if wide_every and not 1 <= wide_len <= 60:
                    raise AuthError("wide length must be 1 to 60 seconds", 400)
                payload["words"] = d.get("words", True) is not False
                payload.update({"wide": wide, "pattern": pattern, "insync": bool(d.get("insync")),
                                "accept_sync": bool(d.get("accept_sync")), "wide_every": wide_every, "wide_len": wide_len})
                if d.get("recorder"):
                    rec = self.clip_paths([d["recorder"]], 1, 1, "sound clip")[0]
                    payload["recorder"] = str(rec.resolve())
                if secs:
                    payload["dur"] = secs
            else:
                kind = "autocut"
                quality = str(d.get("quality") or "use")
                if quality not in ("use", "skip"):
                    raise AuthError("quality must be use or skip", 400)
                protect = [ln.strip() for ln in str(d.get("protect") or "").splitlines() if ln.strip()]
                if len(protect) > 20 or any(len(ln) > 300 for ln in protect):
                    raise AuthError("too many protected parts", 400)
                try:
                    keeps_from_items(protect, source_ids(payload["clips"]), fr)
                except PlanError as e:
                    raise AuthError(str(e), 400) from None
                payload.update({"quality": quality, "buffer": bool(d.get("buffer")), "protect": protect})
                if d.get("seed") is not None:                      # replay a previewed plan exactly (Auto Shots is random)
                    seed = d["seed"]
                    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2 ** 31:
                        raise AuthError("seed must be a whole number", 400)
                    payload["seed"] = seed
                if secs:
                    payload["dur"] = secs
            if output == "timeline":
                kind = "timeline"
            elif output == "plan":
                kind = "autoplan"
            jid = app.store.submit(kind, payload)
            app.auth.record_job(jid, s.email, f"{name}.{ext}")
            app.auth.audit(s.email, "job submit", f"{jid} {name}.{ext} {mode} of {len(paths)} clip(s)"
                           + (f" to {payload['xdcam']['audio_mode'].upper()}" if "xdcam" in payload else ""), self.client_ip())
            self.send_json({"id": jid}, 201)

        def sound_fields(self, d: dict):
            """Optional separate sound clip and the offset the editor confirmed for it."""
            raw = d.get("audio")
            if not raw:
                if d.get("audio_lag_ms") is not None:
                    raise AuthError("an offset was given without a sound clip", 400)
                return None, None
            audio = Path(str(raw))
            if not inside(audio, cfg.media_roots) or not audio.is_file():
                raise AuthError("that sound clip is not in a media folder", 400)
            lag = d.get("audio_lag_ms")
            if isinstance(lag, bool) or not isinstance(lag, (int, float)) or not math.isfinite(lag) \
                    or abs(lag) > MAX_LAG_SECONDS * 1000:
                raise AuthError("confirm the sync offset first (audio_lag_ms, within 2 minutes)", 400)
            return audio, float(lag)

        def submit_sync(self, s: Session):
            if app.auth.limited(f"submit:{s.email}", 30, 60):
                raise AuthError("too many jobs submitted, slow down", 429)
            d = self.body()
            clip, audio = Path(str(d.get("clip", ""))), Path(str(d.get("audio", "")))
            for p, what in ((clip, "picture clip"), (audio, "sound clip")):
                if not inside(p, cfg.media_roots) or not p.is_file():
                    raise AuthError(f"that {what} is not in a media folder", 400)
            jid = app.store.submit("sync", {"clip": str(clip.resolve()), "audio": str(audio.resolve()),
                                            "cache": cfg.cache, "user": s.email, "name": f"sync {clip.stem}"})
            app.auth.record_job(jid, s.email, f"sync {clip.stem}")
            app.auth.audit(s.email, "sync check", f"{jid} {clip.name} / {audio.name}", self.client_ip())
            self.send_json({"id": jid}, 201)

        def wave(self, s: Session, jid: int, q: dict):
            owner = app.auth.owner(jid)
            if owner is None or (owner != s.email and s.role != "admin"):
                raise AuthError("no such job", 404)
            j = app.store.get(jid)
            wavs = ((j or {}).get("result") or {}).get("_wavs")
            if not j or j["kind"] != "sync" or not wavs:
                raise AuthError("no waveform for this job", 404)
            which = (q.get("clip") or [""])[0]
            if which not in wavs:
                raise AuthError("clip must be reference or target", 400)
            try:
                start, dur = float(q["start"][0]), float(q["dur"][0])
                n = int((q.get("n") or ["800"])[0])
                return self.send_json(window_peaks(wavs[which], start, dur, n))
            except (KeyError, ValueError, SyncError):
                raise AuthError("bad waveform window", 400) from None
            except OSError:
                raise AuthError("the analysis files are no longer available; check sync again", 410) from None

        def stream(self, s: Session):
            with app.lock:
                if app.streams.get(s.email, 0) >= cfg.max_streams_per_user:
                    raise AuthError("too many open live views", 429)
                app.streams[s.email] = app.streams.get(s.email, 0) + 1
            try:
                self.send_response(200)
                self._headers("text/event-stream", None, cache="no-cache", extra=[("X-Accel-Buffering", "no")])
                last, last_sent = None, time.monotonic()
                while not app.stop.is_set():
                    cur = app.auth.session(s.token)
                    if cur is None:
                        self.wfile.write(b"event: signedout\ndata: {}\n\n")
                        self.wfile.flush()
                        return
                    snap = json.dumps(app.visible_jobs(cur, everyone=False), default=str)
                    if snap != last:
                        last = snap
                        self.wfile.write(f"event: jobs\ndata: {snap}\n\n".encode())
                        self.wfile.flush()
                        last_sent = time.monotonic()
                    elif time.monotonic() - last_sent > 15:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        last_sent = time.monotonic()
                    app.stop.wait(0.5)
            finally:
                with app.lock:
                    app.streams[s.email] -= 1

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    ssl_ctx = None

    def handle_error(self, request, client_address):
        import ssl
        import sys
        if isinstance(sys.exc_info()[1], (ssl.SSLError, ConnectionError, TimeoutError, OSError)):
            return                                       # TLS probes, aborted downloads and port scans are not errors
        super().handle_error(request, client_address)


def build_app(cfg: WebConfig, start_runner: bool = True) -> tuple[App, Server]:
    store = JobStore(cfg.db)
    sb = SupabaseClient(cfg.supabase_url, cfg.supabase_anon_key) if cfg.supabase_url else None
    auth = Auth(cfg.db, sb, cfg.cached_login_days, cfg.session_hours, cfg.breakglass_user, cfg.breakglass_hash)
    runner = None
    if start_runner:
        runner = Runner(store, RunnerConfig(workers=cfg.workers, work_root=cfg.work, retry_delay=cfg.retry_delay))
    app = App(cfg, store, auth, runner)
    srv = Server((cfg.host, cfg.port), make_handler(app))
    if cfg.https:
        from .tls import make_cert, server_context
        try:
            srv.ssl_ctx = server_context(*make_cert(cfg.cert_dir))
        except RuntimeError as e:
            srv.server_close()
            raise ValueError(f"HTTPS setup failed: {e}") from None
    return app, srv


def startup_problems(cfg: WebConfig, auth: Auth) -> list[str]:
    """V3's refusals: a server on the network needs a login and HTTPS (or an HTTPS proxy in front), or it does not start."""
    bad = []
    if cfg.host not in LOOPBACK:
        if not auth.login_configured():
            bad.append("network mode needs a login. Add one:  python -m newsedit_core users add NAME   (or set up Supabase / break-glass)")
        if not cfg.https and not cfg.behind_proxy:
            bad.append("network mode must use HTTPS or passwords cross the LAN in clear text. Set \"https\": true, or, behind a "
                       "proxy that terminates TLS, \"behind_proxy\": true")
    elif not cfg.local_open and not auth.login_configured():
        bad.append("no login is configured, so nobody could sign in. Add one:  python -m newsedit_core users add NAME   "
                   "(or set \"local_open\": true for one editor on this Mac)")
    return bad


def announce(cfg: WebConfig, auth: Auth) -> None:
    """What to type in the browser (V3's start-up banner)."""
    import sys
    scheme = "https" if cfg.https else "http"
    out = sys.stderr
    print(f"\nNEWS EDIT STRONG V5   login: {'none needed (local_open)' if cfg.local_open else auth.describe_mode()}", file=out)
    print("=" * 60, file=out)
    shown = "127.0.0.1" if cfg.host in LOOPBACK else cfg.host
    print(f"  This machine : {scheme}://127.0.0.1:{cfg.port}" if cfg.host in LOOPBACK or cfg.host == "0.0.0.0"
          else f"  Address      : {scheme}://{shown}:{cfg.port}", file=out)
    if cfg.host == "0.0.0.0":
        from .tls import lan_ips
        for ip in lan_ips():
            print(f"  Other editors: {scheme}://{ip}:{cfg.port}", file=out)
    if cfg.https:
        print(f"\n  First visit shows a certificate warning (self-signed). Install {cfg.cert_dir}/server.crt on each editor's "
              "Mac\n  (Keychain Access, Always Trust) to remove it.", file=out)
    print("  Ctrl+C to stop.\n", file=out)


def serve(cfg: WebConfig) -> None:
    from .jobs import InstanceLock
    with InstanceLock(cfg.db + ".lock"):
        app, httpd = build_app(cfg)
        problems = startup_problems(cfg, app.auth)
        if problems:
            httpd.server_close()
            raise ValueError("REFUSING TO START:\n  - " + "\n  - ".join(problems))
        app.runner.start()
        app.start_watcher()
        announce(cfg, app.auth)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            app.stop.set()
            httpd.shutdown()
            app.runner.stop()
