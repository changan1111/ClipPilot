"""Content fingerprint: size plus sampled content, so renamed or moved copies
of the same file share a cache entry. mtime is deliberately not used.

Trade-off: a same-size edit that only touches unsampled bytes would not change
the fingerprint. Pass full=True to hash everything when that matters.
"""
from __future__ import annotations

import hashlib
import os

HEAD_TAIL = 1024 * 1024
SAMPLE = 256 * 1024
N_SAMPLES = 16


def fingerprint(path, full: bool = False) -> str:
    size = os.path.getsize(path)
    h = hashlib.sha256()
    h.update(b"nep1")
    h.update(size.to_bytes(8, "big"))
    with open(path, "rb") as f:
        if full or size <= 2 * HEAD_TAIL + N_SAMPLES * SAMPLE:
            while chunk := f.read(1024 * 1024):
                h.update(chunk)
        else:
            h.update(f.read(HEAD_TAIL))
            f.seek(size - HEAD_TAIL)
            h.update(f.read(HEAD_TAIL))
            span = size - 2 * HEAD_TAIL - SAMPLE
            for i in range(N_SAMPLES):
                f.seek(HEAD_TAIL + span * i // (N_SAMPLES - 1))
                h.update(f.read(SAMPLE))
    return h.hexdigest()
