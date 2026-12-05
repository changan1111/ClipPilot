"""News presets and the "recommended settings" for one press (V6.3).

Three presets, chosen for how a newsroom works, not for a look:
    breaking  fast: 30 s, bad pictures are still used (in breaking news they are often the only footage), pauses tightened, no speech model
              run (it takes time), no wide-shot rhythm.
    package   the everyday cut: 60 s, bad pictures skipped when there is enough good footage, pauses tightened, filler words out (if the
              speech model is installed), a wide shot every 20 s for 4 s in interviews.
    feature   longer and calmer: 120 s, gentle pause tightening (only pauses over 2 s), fillers kept, a wide shot every 30 s for 5 s.
The length is the preset's, but never more than 80 % of the footage that was chosen. Nothing here is hidden: the screen shows what was set.
"""
from __future__ import annotations

PRESETS = {
    "breaking": {"label": "Breaking", "dur": 30, "quality": "use", "variety": True, "tighten": "standard", "fillers": False, "wide_every": 0, "wide_len": 4},
    "package": {"label": "Package", "dur": 60, "quality": "skip", "variety": True, "tighten": "standard", "fillers": True, "wide_every": 20, "wide_len": 4},
    "feature": {"label": "Feature", "dur": 120, "quality": "skip", "variety": True, "tighten": "gentle", "fillers": False, "wide_every": 30, "wide_len": 5},
}
DEFAULT_PRESET = "package"


def recommend(mode: str, preset: str, durations: list, speech_ready: bool = False, size_ready: bool = False) -> dict:
    """-> {"settings": {...}, "dur": seconds or None, "notes": [...], "suggest_mode": str or None, "preset": name}.
    `durations` = the chosen clips' lengths in seconds (None for a clip that could not be read)."""
    p = PRESETS.get(preset) or PRESETS[DEFAULT_PRESET]
    preset = preset if preset in PRESETS else DEFAULT_PRESET
    known = [d for d in durations if isinstance(d, (int, float)) and d > 0]
    total = sum(known)
    notes: list[str] = []
    settings = {"strategy": "scored", "quality": p["quality"], "buffer": False, "variety": p["variety"], "protect": "", "story_text": "",
                "clip_notes": "", "output": "timeline", "ref_layer": True}
    if mode == "interview":
        settings.update(tighten=p["tighten"], fillers=bool(p["fillers"] and speech_ready), wide_every=p["wide_every"], wide_len=p["wide_len"],
                        words=True, pattern="", insync=False, accept_sync=False)
        if p["fillers"] and not speech_ready:
            notes.append("filler words stay in: the speech model is not installed (run Mac/INSTALL_AND_START.command)")
    elif p["variety"] and not size_ready and mode == "auto":
        notes.append("shot-size variety is skipped: scikit-image is not installed (pip install -r requirements-vision.txt)")
    dur = None
    if mode != "block" and mode != "interview":
        dur = p["dur"]
        if known and total > 0:
            cap = int(total * 0.8)
            if cap < dur:
                dur = max(5, cap)
                notes.append(f"length {dur} s: that is 80 % of the {total:.0f} s of footage chosen")
    suggest = None
    if mode != "interview" and len(known) >= 2 and len(known) == len(durations) and min(known) >= 60 and max(known) <= 1.15 * min(known):
        suggest = "interview"
        notes.append(f"these {len(known)} clips are about the same length: it looks like a multicam interview (try Interview)")
    return {"preset": preset, "settings": settings, "dur": dur, "notes": notes, "suggest_mode": suggest}
