"""Deliver a verified file into the playout folder without playout ever seeing a partial file.

deliver(): verify the file (a failed file is never touched), copy it into the destination under a
hidden temporary name, check the copy by hash, then rename it into place in one atomic step.
If the destination cannot be reached (NAS down, full, unmounted) after a few retries, the file is
kept in a local staging folder and reported as WAITING; flush() delivers waiting files later.

Rules this module keeps:
  * The destination folder is never created. A missing folder usually means an unmounted share,
    and creating it would silently write to the local disk instead.
  * The rename is the last step. A sidecar QC report follows it.
  * A different file with the same name is not replaced unless overwrite is set.
  * Everything is safe to run again: the same file already in place counts as delivered.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from .config import DeliveryProfile, ProjectConfig, RenderProfile, VerifyProfile
from .proc import Cancelled
from .verify import VerifyResult, verify

MANIFEST = "manifest.json"
TEMP_PREFIX = ".deliver-"
TEMP_SUFFIX = ".part"


class DeliverError(RuntimeError):
    pass


class VerificationFailed(DeliverError):
    def __init__(self, result: VerifyResult):
        super().__init__("not delivered, verification " + result.summary())
        self.result = result


class _Conflict(DeliverError):
    """A different file already has this name. Not retried and not staged."""


@dataclass
class DeliveryResult:
    state: str                     # delivered, already_delivered or waiting
    name: str
    destination: Path
    sha256: str
    size: int
    staged: Path | None = None
    verify: VerifyResult | None = None
    message: str = ""
    error: str | None = None       # why a waiting file could not be delivered

    @property
    def delivered(self) -> bool:
        return self.state in ("delivered", "already_delivered")


@dataclass
class Pending:
    directory: Path
    name: str
    destination: Path
    sha256: str
    size: int
    created: str
    last_error: str | None = None


# --- small helpers ---------------------------------------------------------------

def _check_name(name: str) -> str:
    if (not name or name != Path(name).name or "/" in name or "\\" in name
            or name.startswith(".") or name in (".", "..")):
        raise DeliverError(f"{name!r} is not a plain file name")
    return name


def _cancelled(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled("delivery cancelled")


def _sha256(path: Path, chunk: int, cancel=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            _cancelled(cancel)
            b = f.read(chunk)
            if not b:
                return h.hexdigest()
            h.update(b)


def _readback_hash(path: Path, chunk: int, cancel=None) -> str:
    return _sha256(path, chunk, cancel)


def _fsync_dir(d: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_text(path: Path, text: str) -> None:
    tmp = path.with_name(f"{TEMP_PREFIX}{uuid.uuid4().hex[:8]}-{path.name}{TEMP_SUFFIX}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_hashing(src: Path, dst: Path, chunk: int, cancel, progress, label: str) -> str:
    """Copy src to dst, return the sha256 of the bytes read. Flushes to disk before returning."""
    total, done, h = src.stat().st_size, 0, hashlib.sha256()
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            _cancelled(cancel)
            b = fi.read(chunk)
            if not b:
                break
            h.update(b)
            fo.write(b)
            done += len(b)
            if progress:
                progress(label, done, total)
        fo.flush()
        os.fsync(fo.fileno())
    return h.hexdigest()


def clean_stale_temps(folder: Path, hours: float) -> int:
    """Remove leftover temporary copies from crashed runs. Returns how many were removed."""
    n, cutoff = 0, time.time() - hours * 3600
    try:
        for p in folder.iterdir():
            if p.name.startswith(TEMP_PREFIX) and p.name.endswith(TEMP_SUFFIX):
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink()
                        n += 1
                except OSError:
                    pass
    except OSError:
        pass
    return n


# --- publishing into the destination ---------------------------------------------

def _publish_once(src: Path, dest: Path, sha: str, size: int, qc_text: str, prof: DeliveryProfile,
                  cancel, progress) -> str:
    folder = dest.parent
    if not folder.is_dir():
        raise FileNotFoundError(errno.ENOENT, f"destination folder is not available: {folder}")
    clean_stale_temps(folder, prof.stale_temp_hours)
    if dest.exists():
        if dest.stat().st_size == size and _sha256(dest, prof.copy_chunk, cancel) == sha:
            return "already_delivered"
        if not prof.overwrite:
            raise _Conflict(f"{dest.name} already exists in {folder} with different content; "
                            "choose another name or allow overwrite")
    if shutil.disk_usage(folder).free < size + prof.free_space_margin:
        raise OSError(errno.ENOSPC, f"not enough free space in {folder}")
    tmp = folder / f"{TEMP_PREFIX}{uuid.uuid4().hex[:8]}-{dest.name}{TEMP_SUFFIX}"
    try:
        got = _copy_hashing(src, tmp, prof.copy_chunk, cancel, progress, "copy")
        if got != sha:
            raise OSError(errno.EIO, "source changed while it was being copied")
        if tmp.stat().st_size != size:
            raise OSError(errno.EIO, f"copy is {tmp.stat().st_size} bytes, expected {size}")
        if prof.readback_hash and _readback_hash(tmp, prof.copy_chunk, cancel) != sha:
            raise OSError(errno.EIO, "the copy does not match the source when read back")
        _cancelled(cancel)
        os.replace(tmp, dest)                      # the one atomic step
        _fsync_dir(folder)
    finally:
        tmp.unlink(missing_ok=True)
    if qc_text:
        try:
            _atomic_text(dest.with_suffix(".qc.txt"), qc_text)
        except OSError:
            pass                                   # the report is informational; the media is in place
    return "delivered"


def _publish(src: Path, dest: Path, sha: str, size: int, qc_text: str, prof: DeliveryProfile,
             cancel, progress) -> tuple[str | None, str | None]:
    """Try with retries. Returns (state, None) or (None, last_error) if the destination stays unreachable."""
    last = None
    for attempt in range(prof.retries + 1):
        _cancelled(cancel)
        try:
            return _publish_once(src, dest, sha, size, qc_text, prof, cancel, progress), None
        except OSError as e:
            last = f"{type(e).__name__}: {e}"
            if attempt < prof.retries:
                wait = prof.retry_delay * (2 ** attempt)
                if cancel is not None:
                    if cancel.wait(wait):
                        raise Cancelled("delivery cancelled") from None
                else:
                    time.sleep(wait)
    return None, last


# --- staging ---------------------------------------------------------------------

def _stage(src: Path, dest: Path, sha: str, size: int, qc_text: str, staging: Path, prof: DeliveryProfile,
           error: str, cancel, progress) -> Path:
    staging.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(staging).free < size + prof.free_space_margin:
        raise DeliverError(f"destination is unavailable ({error}) and the staging folder {staging} is full")
    job = staging / f"{time.strftime('%Y%m%dT%H%M%S')}-{sha[:8]}-{uuid.uuid4().hex[:4]}"
    job.mkdir()
    try:
        got = _copy_hashing(src, job / dest.name, prof.copy_chunk, cancel, progress, "stage")
        if got != sha:
            raise DeliverError("source changed while it was being staged")
        if qc_text:
            (job / "qc.txt").write_text(qc_text, encoding="utf-8")
        manifest = {"version": 1, "name": dest.name, "destination": str(dest), "sha256": sha, "size": size,
                    "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "last_error": error}
        _atomic_text(job / MANIFEST, json.dumps(manifest, indent=2))     # written last: its presence means complete
    except BaseException:
        shutil.rmtree(job, ignore_errors=True)
        raise
    return job


def pending(staging_dir) -> list[Pending]:
    """Files waiting to be delivered, oldest first."""
    out = []
    root = Path(staging_dir)
    if not root.is_dir():
        return out
    for job in sorted(root.iterdir()):
        m = job / MANIFEST
        if not m.is_file():
            continue
        try:
            d = json.loads(m.read_text(encoding="utf-8"))
            out.append(Pending(job, d["name"], Path(d["destination"]), d["sha256"], int(d["size"]),
                               d.get("created", ""), d.get("last_error")))
        except (OSError, ValueError, KeyError):
            continue
    return out


# --- public API ------------------------------------------------------------------

def deliver(src, dest_dir, name: str | None = None, staging_dir=None, expected_frames: int | None = None,
            cfg: ProjectConfig | None = None, profile: RenderProfile | None = None,
            rules: VerifyProfile | None = None, delivery: DeliveryProfile | None = None,
            progress=None, cancel: threading.Event | None = None, xdcam=None) -> DeliveryResult:
    """Verify `src`, then put it in `dest_dir` atomically (or stage it if the destination is down).

    Raises VerificationFailed (the destination is not touched) if any check fails.
    `progress(stage, done, total)` reports "verify", "copy" and "stage".
    """
    src, dprof = Path(src), delivery or DeliveryProfile()
    if not src.is_file():
        raise DeliverError(f"file not found: {src}")
    name = _check_name(name or src.name)
    dest = Path(dest_dir) / name

    before = src.stat()
    if progress:
        progress("verify", 0, 1)
    vres = verify(src, expected_frames, cfg, profile, rules, cancel, xdcam)
    if progress:
        progress("verify", 1, 1)
    if not vres.passed:
        raise VerificationFailed(vres)

    sha = _sha256(src, dprof.copy_chunk, cancel)
    after = src.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise DeliverError("the file changed while it was being verified; nothing was delivered")

    qc = ""
    side = src.with_suffix(".qc.txt")
    if side.is_file():
        qc = side.read_text(encoding="utf-8", errors="replace").rstrip() + "\n\n"
    qc += vres.report(name)

    state, err = _publish(src, dest, sha, before.st_size, qc, dprof, cancel, progress)
    if state is not None:
        msg = "already in place, nothing to do" if state == "already_delivered" else f"delivered to {dest}"
        return DeliveryResult(state, name, dest, sha, before.st_size, verify=vres, message=msg)
    if staging_dir is None:
        raise DeliverError(f"could not deliver to {dest.parent} ({err}). Give a staging folder to keep "
                           "verified files safely until it is back.")
    job = _stage(src, dest, sha, before.st_size, qc, Path(staging_dir), dprof, err, cancel, progress)
    return DeliveryResult("waiting", name, dest, sha, before.st_size, staged=job, verify=vres, error=err,
                          message=f"destination unavailable ({err}); kept in {job} and waiting to deliver")


def flush(staging_dir, delivery: DeliveryProfile | None = None, progress=None,
          cancel: threading.Event | None = None) -> list[DeliveryResult]:
    """Try to deliver everything waiting in the staging folder. Delivered items are removed from it."""
    dprof, results = delivery or DeliveryProfile(), []
    for p in pending(staging_dir):
        _cancelled(cancel)
        media = p.directory / p.name
        qc_file = p.directory / "qc.txt"
        base = dict(name=p.name, destination=p.destination, sha256=p.sha256, size=p.size, staged=p.directory)
        try:
            ok = media.is_file() and media.stat().st_size == p.size and _sha256(media, dprof.copy_chunk, cancel) == p.sha256
        except OSError as e:
            ok = False
        if not ok:
            results.append(DeliveryResult("waiting", **base, error="staged copy is missing or damaged",
                                          message="staged copy does not match its record; not delivered"))
            continue
        qc = qc_file.read_text(encoding="utf-8") if qc_file.is_file() else ""
        try:
            state, err = _publish(media, p.destination, p.sha256, p.size, qc, dprof, cancel, progress)
        except _Conflict as e:
            results.append(DeliveryResult("waiting", **base, error=str(e), message=str(e)))
            continue
        if state is None:
            results.append(DeliveryResult("waiting", **base, error=err, message=f"still unavailable ({err})"))
            continue
        shutil.rmtree(p.directory, ignore_errors=True)
        results.append(DeliveryResult(state, name=p.name, destination=p.destination, sha256=p.sha256, size=p.size,
                                      message=f"delivered to {p.destination}"))
    return results
