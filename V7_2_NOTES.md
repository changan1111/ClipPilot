# ClipPilot 7.2 - statement cut, loudness, ffmpeg 8

Built on 7.0 (Windows support). Editing logic otherwise unchanged.

## What was added
- **Loudness normalisation.** RenderProfile: loudness_target -23 LUFS (EBU R128; use -24 for ATSC; None = off), loudness_peak -1.5 dBTP, loudness_lra 15.
  The finished programme is measured, then one fixed gain is applied (two-pass). The QC report gets a Loudness line. If the measure or the
  second pass fails, the audio is left as it was and the report says so.
- **ffmpeg 8 fix.** -/filter_complex is used; older ffmpeg falls back to -filter_complex_script.
- **Statement cut (storycut.py, new).** Picture opener, then the confirmed statement, sentence-end snap, +15 s only after confirmation,
  picture-only under 30 s. Wired into autocut, jobs, web and __main__.
- **brief (new).** `python -m newsedit_core brief CLIP.mp4 --story "one line"` proposes the statement range, sentence ends and a summary (local; online OFF).
- **Advanced screen:** Key statement box, sentence ends box, accept-longer tick (ui/index.html, ui/app.js).
- **Auto Shots:** a second chunk of a used shot is no longer a candidate while unused shots remain (editorial.py).

## Tests
Full suite passes on Linux. New: tests/test_storycut.py, loudness test in tests/test_render.py.
Two tests read absolute tone levels and switch loudness normalising off (test_render chunking test, test_syncedit separate-sound test).

## NOT CHECKED - read this
- The speech model on real Tamil audio.
- The online summary.
- The new screen boxes in a browser.
- Everything listed as unchecked in V7_0_NOTES.md (no .bat file has been run on Windows).

## Learning from finished videos (new)
Learning folder:
```
ClipPilot_Learning/
  best_videos/<story type>/        the best finished videos (3,000 to 5,000 in all; scanned ONE time)
  feedback/clippilot/<story type>/    ClipPilot's cut of a story (copy it here)
  feedback/final/<story type>/     the same story finished by the editor (same file name, or the name contains it)
  _learning/                       everything learned (videos.jsonl, feedback.jsonl, patterns.json, suggestions.json). Back it up; do not edit.
  PATTERNS.md   SUGGESTIONS.md     the two reports to read
```
- ONE TIME: `LEARN_SCAN.bat` (or `learn scan FOLDER`). Reads each best video once: shot lengths, opener, cuts per minute, shot sizes (needs scikit-image),
  loudness, silence. Resumable (Ctrl+C, run again). Videos already read are skipped, so adding more later reads only the new ones. Writes PATTERNS.md.
- DAILY: `LEARN_DAILY.bat` (or `learn feedback FOLDER [--clippilot-dir DIR]`). Reads new pairs, skips pairs already read, lists finals that have no ClipPilot cut,
  and writes SUGGESTIONS.md: how the final differs from ClipPilot's cut (story length, opener, shot length, cuts per minute, loudness) and ClipPilot's cuts against the best videos.
- A habit is listed only when at least 10 stories show it and at least 70% go the same way. Compares two finished videos by numbers: it shows WHAT changed, not WHICH shots were swapped.
- Nothing here changes how ClipPilot cuts. A person reads SUGGESTIONS.md and changes the settings. Training a model on the pairs is a later step (a few hundred pairs at least).
- Videos are never changed or moved.
- NOT CHECKED: a run on real newsroom videos, the face-size measure on real footage, speed on 3,000+ videos, any run on Windows. Soft dissolves may be missed as cuts.

## Using what was learned (new)
Settings file (newsedit.network.json / newsedit.web.json), three new optional lines (LEARN_SCAN / LEARN_DAILY write learning_folder for you, once):
```
"learning_folder": "C:\\ClipPilot_Learning",
"learning_story": "",        // a best_videos sub-folder name to use (e.g. "news_package"); empty = all stories together
"learning_apply": true       // false = keep learning but do not let it change the cuts
```
- `learn scan`, `learn report`, `learn feedback` and `learn suggest` also write `_learning/applied.json`: the shortest and longest piece (shot_min, shot_max)
  = the 25th and 75th percentile of shot length (kept inside 2-12 s and 3-20 s). Source: the best videos (at least 100 of that story type), and once
  30 or more editor finals of that story type have been read, the newest 200 finals instead. Absolute targets from finished videos, so nothing compounds.
- ClipPilot reads applied.json at every new job (no restart needed after the first one). The Settings screen shows the learned numbers.
- A number an admin has saved in the Settings screen always wins over the learned one. Saving the form with the learned numbers unchanged does not freeze them.
- Only shot_min and shot_max are used for now. Opener length, cuts per minute and the rest stay in the reports for a person to read; ClipPilot has no setting for them yet.
- Each job's pieces are still chosen by ClipPilot's normal rules inside these limits. Existing jobs are not changed.
- NOT CHECKED: a run on real footage, the Settings screen in a browser, Windows.
