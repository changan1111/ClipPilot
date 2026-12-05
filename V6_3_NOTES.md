# ClipPilot 6.3: news presets, shot-size variety, interview clean-up

All three ideas were written from scratch for ClipPilot from public techniques; no code from other projects was used.

## 1. Recommended settings with news presets
Pick a cut type, choose a **News preset** (Breaking / Package / Feature), press **Use recommended settings**. The screen sets everything
and fills in the length (never more than 80 % of the footage chosen) and says what it set. If the clips look like a multicam interview
(2+ clips of nearly the same length, each over a minute) it suggests Interview.
| | Breaking | Package (default) | Feature |
|---|---|---|---|
| Length | 30 s | 60 s | 120 s |
| Poor pictures | still used | skipped if enough good footage | skipped if enough good footage |
| Interview pauses | standard | standard | gentle |
| Filler words | not removed (no speech run) | removed (if the speech model is installed) | kept |
| Wide shot in interviews | none | every 20 s for 4 s | every 30 s for 5 s |
Defined in `newsedit_core/presets.py`; answered by `POST /api/recommend`.

## 2. Shot-size variety (Auto Shots, scored)
Where a face is visible in the middle frame of a shot (`shotsize.py`), the shot is a close-up (face >= 30 % of the frame height), a medium
(12-30 %) or a wide with people (< 12 %). Choosing the same known size again and again costs 0.12 per piece just before it. Shots with no
visible face have no size, are never rewarded or penalised, and no reason mentions a size for them. The reasons now say, for example,
"changes the shot size (medium shot after a close-up)", and the measurement (shot size, face height %) is in the plan.
Needs `pip install -r requirements-vision.txt` (scikit-image). Without it, or with the box unticked under Advanced, the cut is exactly V6.2's.
**Limit:** only shots with a front-facing face get a size, so a fire, a street or a building has none.

## 3. Interview clean-up
In Interview mode: **Tighten long pauses** (off / gentle / standard / tight) and **Remove filler words**.
- Pauses are found from the microphones' own loudness (no speech model, any language) and shortened to a short natural pause.
- Fillers (um, uh, er ...) come from the speech model, and only a filler with a clean gap beside it (0.12 s) is removed, cut 0.06 s clear of
  the neighbouring words. A glued filler is left in. Set your own list with `NEWSEDIT_FILLERS` (comma separated).
- Nothing is reordered or reworded; only frames inside a pause or a flanked filler are taken out.
- Every removal is listed in the preview with a tick box: untick one and preview again to keep it.
- A join on the same close camera is hidden by cutting to the wide; if that is not possible it is flagged "jump cut" for a person to look at.
- The length asked for is kept: the clean-up works on a longer stretch and the programme is trimmed back to N seconds.

## Please test on your own footage (I could not)
- Filler words with the real Whisper model: I had no model in the build environment, so the transcript was simulated in the tests. Whisper often
  drops "um"/"uh"; the prompt that keeps them helps but is not perfect, and the "base" model in Tamil or Hindi will hear fewer of them.
  Try a real interview and read the list in the preview before trusting it.
- Shot size with real news footage (the detector was checked on a photo and synthetic frames only).
- The original-layer lanes in Final Cut Pro (from 6.2).

## Files
New: `shotsize.py`, `cleanup.py`, `presets.py`, `requirements-vision.txt`, tests `test_v63_*.py`.
Changed: `editorial.py`, `autocut.py`, `interview.py`, `jobs.py`, `web.py`, `words.py` (optional prompt), `doctor.py`, UI files, `THIRD_PARTY_LICENSES.md`.
