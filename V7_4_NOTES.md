# ClipPilot 7.4 - two branches merged into one

7.4 joins two lines of work that both started from 7.0 (Windows support):
- the **7.2 / 7.3 line** (loudness, statement cut, brief, learning from finished videos, replacement learning): see V7_2_NOTES.md and V7_3_NOTES.md;
- the **7.1 line** (voice-over and music, the "folders ClipPilot can use" fix): see V7_1_NOTES.md.
Nothing was dropped from either. The merge was a three-way merge against 7.0. `web.py` and `jobs.py` merged without a textual conflict; the only conflicts
were version lines in `__init__.py`, the installer and INSTALL.md. Version labels are now one number (7.4.0); the 7.2/7.3 package had three different ones.

## One real interaction found and fixed
The 7.2 render sets the programme's loudness (-23 LUFS) BEFORE the voice-over and music of 7.1 are laid on it, so a mixed video was no longer at the target.
The mix now measures the finished mix and sets one fixed gain again (the same measure-then-gain the render uses), and the QC report gets a
"Loudness (after the mix)" line. Tested: a mix set to -23 and to -16 LUFS lands within 1 LU of the target, and a video rendered through the server with a
voice-over and music is delivered within 1.5 LU of -23 LUFS.

## What 7.4 contains
- Windows and Mac installs (7.0), the simple screen and the /advanced screen.
- Voice-over and music with start, end and level in dB; the folders panel; warnings shown under "Done" (7.1).
- Loudness normalisation on every render, ffmpeg 8 compatibility, statement cut with sentence-end snap and "+15 s only after you accept", the local `brief`
  command, learning from the best finished videos (LEARN_SCAN, LEARN_DAILY), and replacement learning (7.2, 7.3).
- Two guides: INSTALL_ClipPilot_7_4_Mac.pdf and INSTALL_ClipPilot_7_4_Windows.pdf.

## Not in 7.4 (so you know)
- The statement box and sentence ends are only on the /advanced screen. The simple screen has no "one thing viewers must take away" box and no confirm-the-bite step yet.
- The statement cut places the statement last, after the picture; there is no closing picture after it and no picture laid over the statement's sound.
  Long cuts are not capped by a speech share that grows with the length; the numbers are in code (StoryRules), not on a screen.
- The loudness target is a render-profile setting, not on a screen.

## NOT checked
Real newsroom footage, the speech model on real Tamil audio, the new boxes in a browser, learning on thousands of real videos, and any file on a real Windows PC.
Everything was tested on Linux, one test file at a time.
