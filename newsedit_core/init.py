"""`init`: write a ready-to-run settings file for a Mac, so the .command files can start the server with no editing. From V3's launchers.

  python -m newsedit_core init            one editor on this Mac: local_open (no sign-in), browser on 127.0.0.1
  python -m newsedit_core init --network  the whole newsroom: 0.0.0.0, HTTPS, sign-in required

The folders follow V3's defaults (stage folder and playout inbox on the Desktop, media from the usual places). Existing files are never overwritten
without --force. The playout folder is created only when it is inside the home folder (a share that is not mounted must not be faked).
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def default_settings(base: Path, network: bool = False, home: Path | None = None, windows: bool | None = None) -> dict:
    home = Path(home or os.path.expanduser("~"))
    data = base / "data"
    roots = [str(home / d) for d in ("Movies", "Videos", "Desktop", "Downloads") if (home / d).is_dir()] or [str(home)]
    if Path("/Volumes").is_dir():
        roots.append("/Volumes")
    out_base = (home / "ClipPilot") if (os.name == "nt" if windows is None else windows) else (home / "Desktop")       # Windows: the Desktop is often redirected to OneDrive
    cfg = {
        "host": "0.0.0.0" if network else "127.0.0.1",
        "port": 8765,
        "db": str(data / "newsedit.db"),
        "cache": str(data / "cache"),
        "work": str(data / "work"),
        "output_root": str(data / "out"),
        "staging": str(data / "staging"),
        "dest": str(out_base / "PLAYOUT_INBOX"),
        "stage_dir": str(out_base / "EXPORT_STAGE"),
        "media_roots": roots,
        "scan_clips": False,                    # media folders can be huge: clips come in by drop, paste or the chooser
        "xdcam_delivery": True,                 # V3's house format: MXF XDCAM HD422 50 Mbps 1080i25
        "xdcam_audio_mode": "pcr",
        "story_names": True,                    # DDMMYY_SLUG_HHMM
        "event_name": "NEWS AUTO",
        "qc_watch": False,
        "smart_render": False,
        "cert_dir": str(base / "certs"),
    }
    if network:
        cfg.update({"https": True, "local_open": False})
    else:
        cfg.update({"https": False, "local_open": True})
    return cfg


def write_settings(path, network: bool = False, force: bool = False, home: Path | None = None) -> tuple[Path, list[str]]:
    """-> (settings file, notes). Raises FileExistsError if it exists and `force` is not set."""
    path = Path(path)
    if path.exists() and not force:
        raise FileExistsError(f"{path} already exists (use --force to replace it)")
    cfg = default_settings(path.resolve().parent, network, home)
    notes: list[str] = []
    for key in ("cache", "work", "output_root", "staging"):
        Path(cfg[key]).mkdir(parents=True, exist_ok=True)
    homep = Path(home or os.path.expanduser("~")).resolve()
    for key in ("dest", "stage_dir"):
        p = Path(cfg[key])
        try:
            inside_home = p.resolve().is_relative_to(homep)
        except OSError:
            inside_home = False
        if inside_home:
            try:
                p.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                notes.append(f"could not create {p}: {e}")
        else:
            notes.append(f"{p} is not created automatically (mount it, then run: python -m newsedit_core doctor --config {path})")
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return path, notes
