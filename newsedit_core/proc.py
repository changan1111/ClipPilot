"""Run external tools with a timeout and kill the whole process tree."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass


class ToolError(RuntimeError):
    pass


class Cancelled(ToolError):
    pass


class Stalled(ToolError):
    pass


@dataclass
class Result:
    returncode: int
    stdout: object   # str or bytes
    stderr: str


def require_tools() -> None:
    missing = [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]
    if missing:
        raise ToolError(
            f"Required tool(s) not found on PATH: {', '.join(missing)}. "
            "Install ffmpeg and make sure `ffmpeg` and `ffprobe` run in a terminal.")


def _kill_tree(p: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                           capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _activity(path) -> tuple | None:
    try:
        st = os.stat(path)
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def run(cmd: list[str], timeout: float, text: bool = True, cancel=None,
        stall_file=None, stall_timeout: float | None = None) -> Result:
    """Run a tool. `cancel` is an optional threading.Event; setting it stops the tool.

    Watchdog: if `stall_file` (e.g. ffmpeg's -progress file) and `stall_timeout` are given, the tool is
    killed with Stalled when that file has not changed for `stall_timeout` seconds."""
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
    deadline = time.monotonic() + timeout
    watch = stall_file is not None and bool(stall_timeout)
    last_seen, last_change = _activity(stall_file) if watch else None, time.monotonic()
    try:
        while True:
            try:
                out, err = p.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    _kill_tree(p)
                    p.communicate()
                    raise Cancelled(f"{cmd[0]} cancelled") from None
                if watch:
                    seen = _activity(stall_file)
                    if seen != last_seen:
                        last_seen, last_change = seen, time.monotonic()
                    elif time.monotonic() - last_change > stall_timeout:
                        _kill_tree(p)
                        p.communicate()
                        raise Stalled(f"{cmd[0]} made no progress for {stall_timeout:.0f}s and was stopped") from None
                if time.monotonic() > deadline:
                    _kill_tree(p)
                    p.communicate()
                    raise ToolError(f"{cmd[0]} timed out after {timeout:.0f}s and was stopped") from None
    except BaseException:
        if p.poll() is None:
            _kill_tree(p)
        raise
    err_text = err.decode("utf-8", "replace")
    if text:
        out = out.decode("utf-8", "replace")
    return Result(p.returncode, out, err_text)
