"""QC watch, as in V3: the editor exports the finished programme from Final Cut Pro into a STAGE folder; this checks it and,
if it passes, hands it to the playout. A file that fails stays in the stage folder with the reason in the event list.

- A file counts as finished copying when its size has not changed between two looks (Final Cut Pro grows the file while exporting).
- The planned length (remembered under the story name by the timeline and autocut jobs) is compared with the export, within a
  tolerance in seconds, because the editor may legitimately trim. No planned length known: the length is not judged.
- The check is the same verification the web jobs use (the broadcast spec when XDCAM delivery is on, decode, audio). Loudness is
  reported but does not block an editor's export: the editor mixed it.
- Hand-over is `deliver()`: atomic, verified again, and if the playout is down the file waits in staging and is sent when it is back.
  The stage file is removed once the playout or staging has it (moved, as in V3).
"""
from __future__ import annotations

import collections
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import DeliveryProfile, VerifyProfile
from .deliver import DeliverError, VerificationFailed, deliver
from .proc import run

EXTENSIONS = (".mxf", ".mov", ".mp4")


@dataclass
class WatchEvent:
    when: float
    status: str            # CHECK, PASS, WAIT or FAIL
    name: str
    detail: str

    def to_dict(self) -> dict:
        return {"when": self.when, "status": self.status, "name": self.name, "detail": self.detail}


def probe_seconds(path) -> float | None:
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)], 60)
    try:
        return float(json.loads(r.stdout)["format"]["duration"])
    except (ValueError, KeyError, TypeError):
        return None


@dataclass
class StageWatcher:
    stage_dir: Path
    dest: str
    staging: str
    planned: object                      # planned(filename) -> frames or None
    fps: float = 25.0
    tolerance_seconds: float = 3.0
    xdcam: object = None                 # XDCAMProfile when the playout takes broadcast MXF
    rules: VerifyProfile = field(default_factory=lambda: VerifyProfile(loudness_severity="warn"))
    delivery: DeliveryProfile = field(default_factory=DeliveryProfile)
    events: collections.deque = field(default_factory=lambda: collections.deque(maxlen=50))
    enabled: bool = False
    _seen: dict = field(default_factory=dict)         # path -> last size
    _done: dict = field(default_factory=dict)         # path -> (size, mtime) already judged and rejected
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def log(self, status: str, name: str, detail: str) -> None:
        self.events.appendleft(WatchEvent(time.time(), status, name, detail))

    def poll(self) -> int:
        """One look at the stage folder. Returns how many files were judged. Safe to call from a timer."""
        if not self.enabled or not Path(self.stage_dir).is_dir():
            return 0
        judged = 0
        with self._lock:
            for p in sorted(Path(self.stage_dir).iterdir()):
                if not p.is_file() or p.name.startswith(".") or p.suffix.lower() not in EXTENSIONS:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                key = str(p)
                prev = self._seen.get(key)
                self._seen[key] = st.st_size
                if prev is None or prev != st.st_size or st.st_size == 0:
                    continue                                   # still being written, or just appeared
                if self._done.get(key) == (st.st_size, st.st_mtime_ns):
                    continue                                   # rejected earlier and not changed since
                self._seen.pop(key, None)
                self._judge(p, st)
                judged += 1
            for k in [k for k in self._seen if not Path(k).exists()]:
                self._seen.pop(k, None)
            for k in [k for k in self._done if not Path(k).exists()]:
                self._done.pop(k, None)
        return judged

    def _judge(self, p: Path, st, keep_source: bool = False, manual: bool = False) -> None:
        self.log("CHECK", p.name, "manual QC requested" if manual else "export finished, running QC")
        planned = self.planned(p.name)
        reject = lambda why: (self.log("FAIL", p.name, why), self._done.__setitem__(str(p), (st.st_size, st.st_mtime_ns)))
        if planned is not None:
            dur = probe_seconds(p)
            exp = planned / self.fps
            if dur is None:
                return reject("the file cannot be read")
            if abs(dur - exp) > self.tolerance_seconds:
                return reject(f"duration {dur:.1f}s against {exp:.1f}s planned (allowed +/- {self.tolerance_seconds:g}s)")
        try:
            res = deliver(p, self.dest, p.name, self.staging, None, rules=self.rules, delivery=self.delivery, xdcam=self.xdcam)
        except VerificationFailed as e:
            return reject(e.result.summary())
        except DeliverError as e:
            return reject(str(e))
        except Exception as e:                                  # never let one bad file stop the watcher
            return reject(f"unexpected: {e}")
        if res.delivered:
            if not keep_source:
                p.unlink(missing_ok=True)
            self.log("PASS", p.name, f"QC passed, moved to the playout" + (f" (planned {planned / self.fps:.1f}s)" if planned else ""))
        else:
            if not keep_source:
                p.unlink(missing_ok=True)                       # verified and staged: the staging copy is sent when the playout is back
            self.log("WAIT", p.name, "QC passed but the playout is not reachable; held in staging and sent when it is back")

    def check_file(self, path) -> None:
        """Manual "QC one file now" (as in V3): the same checks and hand-over as the watch, on a file the editor names, whether or not
        the watch is on. A file in the stage folder is moved to the playout like an export; any other file is copied and left where it is."""
        p = Path(path)
        with self._lock:
            try:
                st = p.stat()
            except OSError as e:
                self.log("FAIL", p.name, f"the file cannot be read: {e}")
                return
            try:
                in_stage = p.resolve().is_relative_to(Path(self.stage_dir).resolve())
            except OSError:
                in_stage = False
            self._judge(p, st, keep_source=not in_stage, manual=True)

    def check_file_async(self, path) -> threading.Thread:
        """Start the manual check in the background (a full decode can take minutes); the result lands in the event list."""
        t = threading.Thread(target=self._safe_check, args=(path,), daemon=True)
        t.start()
        return t

    def _safe_check(self, path) -> None:
        try:
            self.check_file(path)
        except Exception as e:                                  # never lose the reason
            self.log("FAIL", Path(path).name, f"unexpected: {e}")

    def run(self, stop: threading.Event, interval: float = 3.0) -> None:
        while not stop.wait(interval):
            try:
                self.poll()
            except Exception as e:
                self.log("FAIL", "-", f"watcher error: {e}")
