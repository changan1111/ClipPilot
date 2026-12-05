"""Sign-in, sessions, rate limits, audit log and per-user job history. Standard library only.

Sign-in order:
  1. The break-glass local admin (one account from the config), always audited.
  1b. V4 (from V3): local accounts kept in this database (`python -m newsedit_core users add NAME`). They work with no
     internet and no Supabase. A local account can be disabled or revoked; revoking ends its sessions at once.
  2. Supabase email + password. On success the password is also kept as a salted scrypt hash that
     expires, so editors can still sign in if Supabase is unreachable.
  3. The offline cache, used ONLY when Supabase cannot be reached. If Supabase says the password
     is wrong, the cached copy is deleted.
Everything is in the same SQLite database as the job queue.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROLES = ("editor", "admin")
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1

SCHEMA = """
create table if not exists users(email text primary key, role text not null, hash text not null,
  cached_at real not null, expires_at real not null);
create table if not exists sessions(token_hash text primary key, email text not null, role text not null,
  kind text not null, created real not null, expires real not null, ip text);
create table if not exists attempts(key text not null, ts real not null);
create index if not exists attempts_key on attempts(key, ts);
create table if not exists audit(id integer primary key autoincrement, ts real not null, user text,
  action text not null, detail text, ip text);
create table if not exists accounts(email text primary key, role text not null, hash text not null,
  disabled integer not null default 0, created real not null);
create table if not exists revoked(email text primary key, ts real not null);
create table if not exists job_owner(job_id integer primary key, user text not null, name text, created real not null);
create index if not exists job_owner_user on job_owner(user, job_id);
create table if not exists feedback(user text not null, job_id integer not null, piece integer not null, ts real not null,
  mode text, verdict text not null, confidence real, flagged integer not null, reason text, note text,
  primary key(user, job_id, piece));
create table if not exists shot_memory(job_id integer not null, piece integer not null, path text not null, start real not null, end real not null,
  verdict text not null, user text not null, ts real not null, primary key(job_id, piece));
create index if not exists shot_memory_path on shot_memory(path, ts);
"""


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


class AuthRejected(Exception):
    """Supabase answered and said no."""


class AuthUnavailable(Exception):
    """Supabase could not be reached or gave a server error."""


def hash_password(password: str, n: int = SCRYPT_N) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=n, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${n}${SCRYPT_R}${SCRYPT_P}${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, h = stored.split("$")
        if kind != "scrypt":
            return False
        want = base64.b64decode(h)
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=len(want))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want)


class SupabaseClient:
    """Email + password sign-in against Supabase Auth (GoTrue). Only the answer matters; no token is kept."""

    def __init__(self, url: str, anon_key: str, timeout: float = 5.0):
        self.url, self.key, self.timeout = url.rstrip("/"), anon_key, timeout

    def sign_in(self, email: str, password: str) -> dict:
        req = urllib.request.Request(
            f"{self.url}/auth/v1/token?grant_type=password", method="POST",
            data=json.dumps({"email": email, "password": password}).encode(),
            headers={"apikey": self.key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403, 422):
                raise AuthRejected() from None
            raise AuthUnavailable(f"HTTP {e.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise AuthUnavailable(str(e)) from None
        user = data.get("user") or {}
        role = (user.get("app_metadata") or {}).get("role")
        return {"email": (user.get("email") or email).lower(), "role": role if role in ROLES else "editor"}


@dataclass
class Session:
    token: str
    email: str
    role: str
    kind: str          # local, supabase, cached, breakglass or open (local-open mode)
    expires: float


class Auth:
    def __init__(self, db_path, supabase: SupabaseClient | None = None, cached_login_days: float = 7.0,
                 session_hours: float = 12.0, breakglass_user: str = "", breakglass_hash: str = "",
                 clock=time.time):
        self.path, self.sb, self.clock = str(db_path), supabase, clock
        self.cache_days, self.session_hours = cached_login_days, session_hours
        self.bg_user, self.bg_hash = breakglass_user.strip().lower(), breakglass_hash
        self._local = threading.local()
        self.c.executescript(SCHEMA)

    @property
    def c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("pragma journal_mode=wal")
            con.execute("pragma busy_timeout=30000")
            self._local.con = con
        return con

    # audit and limits
    def audit(self, user: str | None, action: str, detail: str = "", ip: str | None = None) -> None:
        self.c.execute("insert into audit(ts,user,action,detail,ip) values(?,?,?,?,?)",
                       (self.clock(), user, action, detail, ip))

    def feedback_add(self, user: str, job_id: int, mode: str, piece: int, verdict: str, confidence, flagged: bool,
                     reason: str, note: str = "") -> None:
        """An editor's verdict on one planned piece (accept or reject); a second verdict on the same piece replaces the first."""
        self.c.execute("insert or replace into feedback(user,job_id,piece,ts,mode,verdict,confidence,flagged,reason,note) "
                       "values(?,?,?,?,?,?,?,?,?,?)",
                       (user, job_id, piece, self.clock(), mode, verdict, confidence, 1 if flagged else 0, reason, note))

    def memory_add(self, user: str, job_id: int, piece: int, path: str, start: float, end: float, verdict: str) -> None:
        """V6.3 edit memory: which part of which clip an editor marked right or wrong (a second verdict on the same piece replaces the first)."""
        self.c.execute("insert or replace into shot_memory(job_id,piece,path,start,end,verdict,user,ts) values(?,?,?,?,?,?,?,?)",
                       (job_id, piece, path, float(start), float(end), verdict, user, self.clock()))

    def memory_rows(self, paths, asof: float | None = None, limit: int = 300) -> list[dict]:
        """Verdicts on parts of these clips, newest first, only those given at or before `asof` (so a plan can be repeated exactly)."""
        paths = [str(p) for p in paths]
        if not paths:
            return []
        q = ",".join("?" * len(paths))
        args = list(paths) + [self.clock() if asof is None else float(asof), int(limit)]
        return [{"path": r["path"], "start": r["start"], "end": r["end"], "verdict": r["verdict"], "ts": r["ts"]}
                for r in self.c.execute(f"select path,start,end,verdict,ts from shot_memory where path in ({q}) and ts<=? order by ts desc limit ?", args)]

    def feedback_summary(self) -> list[dict]:
        """How often editors accepted what the planner proposed, per mode and confidence band: the real accuracy, from real use."""
        def band(c):
            return "unknown" if c is None else "low (under 0.55)" if c < 0.55 else "medium (0.55 to 0.8)" if c < 0.8 else "high (0.8 and over)"
        agg: dict = {}
        for r in self.c.execute("select mode, confidence, verdict from feedback"):
            a = agg.setdefault((r["mode"] or "", band(r["confidence"])), {"accept": 0, "reject": 0})
            a[r["verdict"]] += 1
        out = []
        for (mode, b), a in sorted(agg.items()):
            n = a["accept"] + a["reject"]
            out.append({"mode": mode, "confidence": b, "accepted": a["accept"], "rejected": a["reject"],
                        "accept_rate": round(a["accept"] / n, 2) if n else None})
        return out

    def audit_log(self, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self.c.execute("select * from audit order by id desc limit ?", (limit,))]

    def count(self, key: str, window: float) -> int:
        return self.c.execute("select count(*) n from attempts where key=? and ts>?",
                              (key, self.clock() - window)).fetchone()["n"]

    def add(self, key: str) -> None:
        self.c.execute("insert into attempts(key,ts) values(?,?)", (key, self.clock()))

    def clear(self, key: str) -> None:
        self.c.execute("delete from attempts where key=?", (key,))

    def limited(self, key: str, limit: int, window: float) -> bool:
        """Record one use of `key`; True if that went over `limit` per `window` seconds."""
        self.c.execute("delete from attempts where ts<?", (self.clock() - 86400,))
        self.add(key)
        return self.count(key, window) > limit

    # sign-in
    def login(self, email: str, password: str, ip: str = "") -> Session:
        email = (email or "").strip().lower()
        if not email or not password or len(email) > 254 or len(password) > 1024:
            raise AuthError("email and password are required", 400)
        if self.limited(f"login-ip:{ip}", 30, 600) or self.count(f"fail-ip:{ip}", 900) >= 20 \
                or self.count(f"fail-user:{email}", 900) >= 10:
            self.audit(email, "login blocked", "too many attempts", ip)
            raise AuthError("too many attempts, try again later", 429)

        def fail(why: str, status: int = 401):
            self.add(f"fail-ip:{ip}")
            self.add(f"fail-user:{email}")
            self.audit(email, "login failed", why, ip)
            raise AuthError("wrong email or password" if status == 401 else why, status)

        if self.bg_user and email == self.bg_user:
            if not (self.bg_hash and verify_password(password, self.bg_hash)):
                fail("break-glass password wrong")
            self.audit(email, "BREAK-GLASS login", "local admin signed in", ip)
            return self._session(email, "admin", "breakglass", ip, hours=min(self.session_hours, 1.0))

        if email in self.revoked():
            fail("this login has been revoked")
        acc = self.c.execute("select * from accounts where email=?", (email,)).fetchone()
        if acc is not None:
            if acc["disabled"]:
                fail("local account is disabled")
            if not verify_password(password, acc["hash"]):
                fail("local password wrong")
            self.clear(f"fail-user:{email}")
            self.audit(email, "login", "local account", ip)
            return self._session(email, acc["role"], "local", ip)

        if self.sb is not None:
            try:
                who = self.sb.sign_in(email, password)
            except AuthRejected:
                self.c.execute("delete from users where email=?", (email,))     # also drops a stale offline login
                fail("rejected by sign-in service")
            except AuthUnavailable as e:
                return self._offline(email, password, ip, str(e), fail)
            self._remember(email, who["role"], password)
            self.clear(f"fail-user:{email}")
            self.audit(email, "login", "supabase", ip)
            return self._session(email, who["role"], "supabase", ip)
        return self._offline(email, password, ip, "no sign-in service configured", fail)

    def _remember(self, email: str, role: str, password: str) -> None:
        now = self.clock()
        self.c.execute("insert or replace into users(email,role,hash,cached_at,expires_at) values(?,?,?,?,?)",
                       (email, role, hash_password(password), now, now + self.cache_days * 86400))

    def _offline(self, email, password, ip, why, fail) -> Session:
        row = self.c.execute("select * from users where email=?", (email,)).fetchone()
        if row is None or row["expires_at"] < self.clock():
            if row is not None:
                self.c.execute("delete from users where email=?", (email,))
            fail(f"sign-in service unavailable ({why}) and no valid offline login", 503)
        if not verify_password(password, row["hash"]):
            fail("offline password wrong")
        self.clear(f"fail-user:{email}")
        self.audit(email, "login", f"OFFLINE (cached) because: {why}", ip)
        return self._session(email, row["role"], "cached", ip)

    # local accounts and revocation (V3's manage_users, now in the database)
    @staticmethod
    def norm(ident: str) -> str:
        return (ident or "").strip().lower()

    def account_add(self, name: str, password: str, role: str = "editor") -> str:
        name = self.norm(name)
        if not name or len(name) > 254 or any(ch.isspace() for ch in name):
            raise AuthError("the name must be 1 to 254 characters with no spaces", 400)
        if role not in ROLES:
            raise AuthError(f"role must be one of {', '.join(ROLES)}", 400)
        if len(password or "") < 8:
            raise AuthError("the password must be at least 8 characters", 400)
        if len(password) > 1024:
            raise AuthError("the password is too long", 400)
        old = self.c.execute("select created from accounts where email=?", (name,)).fetchone()
        self.c.execute("insert or replace into accounts(email,role,hash,disabled,created) values(?,?,?,0,?)",
                       (name, role, hash_password(password), old["created"] if old else self.clock()))
        self.drop_sessions_for(name)                     # a changed password ends the sessions made with the old one
        return name

    def account_remove(self, name: str) -> bool:
        name = self.norm(name)
        n = self.c.execute("delete from accounts where email=?", (name,)).rowcount
        self.drop_sessions_for(name)
        return bool(n)

    def account_set_disabled(self, name: str, disabled: bool) -> bool:
        name = self.norm(name)
        n = self.c.execute("update accounts set disabled=? where email=?", (1 if disabled else 0, name)).rowcount
        if n and disabled:
            self.drop_sessions_for(name)
        return bool(n)

    def accounts(self) -> list[dict]:
        rev = self.revoked()
        return [{"name": r["email"], "role": r["role"], "disabled": bool(r["disabled"]), "revoked": r["email"] in rev}
                for r in self.c.execute("select * from accounts order by email")]

    def revoked(self) -> set[str]:
        return {r["email"] for r in self.c.execute("select email from revoked")}

    def revoke(self, ident: str, on: bool = True) -> None:
        """Cut a person off NOW, whatever kind of login they use (local, Supabase or offline cache)."""
        ident = self.norm(ident)
        if on:
            self.c.execute("insert or replace into revoked(email,ts) values(?,?)", (ident, self.clock()))
            self.c.execute("delete from users where email=?", (ident,))        # also the offline copy of the password
            self.drop_sessions_for(ident)
        else:
            self.c.execute("delete from revoked where email=?", (ident,))

    def drop_sessions_for(self, ident: str) -> int:
        return self.c.execute("delete from sessions where email=?", (self.norm(ident),)).rowcount

    def cache_list(self) -> list[dict]:
        """Who could still sign in with no internet (their password was remembered after a Supabase sign-in)."""
        return [{"name": r["email"], "cached_at": r["cached_at"], "expires_at": r["expires_at"]}
                for r in self.c.execute("select email,cached_at,expires_at from users order by email")]

    def cache_clear(self, name: str | None = None) -> int:
        if name:
            return self.c.execute("delete from users where email=?", (self.norm(name),)).rowcount
        return self.c.execute("delete from users").rowcount

    def login_configured(self) -> bool:
        """True if somebody can sign in at all. Without it a server on the network would be open to anyone."""
        return bool(self.sb or self.bg_user or self.c.execute("select 1 from accounts limit 1").fetchone())

    def describe_mode(self) -> str:
        n = self.c.execute("select count(*) n from accounts").fetchone()["n"]
        parts = ([f"{n} local account(s)"] if n else []) + (["Supabase"] if self.sb else []) \
            + (["break-glass admin"] if self.bg_user else [])
        return " + ".join(parts) if parts else "NO LOGIN CONFIGURED"

    # sessions
    def _session(self, email: str, role: str, kind: str, ip: str, hours: float | None = None) -> Session:
        token = secrets.token_urlsafe(32)
        now = self.clock()
        exp = now + (hours or self.session_hours) * 3600
        self.c.execute("insert into sessions(token_hash,email,role,kind,created,expires,ip) values(?,?,?,?,?,?,?)",
                       (hashlib.sha256(token.encode()).hexdigest(), email, role, kind, now, exp, ip))
        self.c.execute("delete from sessions where expires<?", (now,))
        return Session(token, email, role, kind, exp)

    def session(self, token: str | None) -> Session | None:
        if not token:
            return None
        h = hashlib.sha256(token.encode()).hexdigest()
        r = self.c.execute("select * from sessions where token_hash=?", (h,)).fetchone()
        if r is None:
            return None
        if r["expires"] < self.clock():
            self.c.execute("delete from sessions where token_hash=?", (h,))
            return None
        dead = self.c.execute("select 1 from revoked where email=?", (r["email"],)).fetchone() is not None
        if r["kind"] == "local" and not dead:
            acc = self.c.execute("select disabled from accounts where email=?", (r["email"],)).fetchone()
            dead = acc is None or bool(acc["disabled"])
        if dead:
            self.c.execute("delete from sessions where token_hash=?", (h,))
            return None
        return Session(token, r["email"], r["role"], r["kind"], r["expires"])

    def logout(self, token: str | None) -> None:
        if token:
            self.c.execute("delete from sessions where token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))

    # who owns which job
    def record_job(self, job_id: int, user: str, name: str) -> None:
        self.c.execute("insert or replace into job_owner(job_id,user,name,created) values(?,?,?,?)",
                       (job_id, user, name, self.clock()))

    def owner(self, job_id: int) -> str | None:
        r = self.c.execute("select user from job_owner where job_id=?", (job_id,)).fetchone()
        return r["user"] if r else None

    def owned_ids(self, user: str | None, limit: int = 200) -> list[int]:
        q, a = "select job_id from job_owner", []
        if user is not None:
            q, a = q + " where user=?", [user]
        return [r["job_id"] for r in self.c.execute(q + " order by job_id desc limit ?", a + [limit])]
