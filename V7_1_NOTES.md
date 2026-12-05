# ClipPilot 7.1 - voice-over and music, and "not found in the media folders" fixed

## 1. Clip "not found in the media folders" (reported on Windows)
Cause: ClipPilot only reads clips from the folders listed in `media_roots`, and the clip was somewhere else. The code that looks a name up is fine
(tested with the reported name, dots and spaces included); the problem was that the message did not say what to do.
- The message now lists the folders ClipPilot looks in and says what to do.
- New panel **Folders ClipPilot can use for clips**: an admin types the folder (for example `D:\Footage`) and presses Add folder; the clip can be dropped again at once.
  Added folders are kept in `data/media_roots_added.json` and survive a restart. Only folders added from the screen can be removed there; the settings file's folders stay in the settings file.
- Safety: only an admin can add; a whole drive, the certificate folder and the `data` folder are refused; only media files are ever read from a folder.
- The search for a dropped name on Windows (no Spotlight) now looks at up to 100,000 files per folder instead of 20,000.
- Local mode (START_LOCAL): the person at the machine is the admin, so the panel is available there too.

## 2. Voice-over and music on the finished video
After the plan appears: *Voice-over and music (optional)*. For each track: file, **Start at**, **End at**, **Level in dB**, **Fade**.
- Times are seconds on the finished video (5, 0:05, 1:30). Empty End = the end of the file, or of the video.
- Levels: 0 dB as recorded; defaults voice 0 dB, music -20 dB. Range -60 to +12.
- *More audio options*: start from a second inside each file, how far the clips' own sound is lowered while the voice speaks (default -12 dB),
  and an extra dip of the music under the voice (default 0). Levels change over 0.5 s, never with a click.
- Rendered video: the full mix with ffmpeg; the picture is copied untouched. Timeline file: both tracks as connected audio clips (lanes -3 and -4,
  roles dialogue and music) at their start, end and level. Fades, the dip and the lowering of the clips' own sound are not written into the timeline file (the job says so).
- Mistakes are refused with a reason (end before start, a time past the end of the video, a level out of range, a file outside the media folders).
  A file shorter than its window ends early and says so; nothing is looped. These errors are not retried.
- ClipPilot supplies no music and no voice. Use a track you are licensed to use.
- Measured in tests on generated tones: voice at -3 dB came out at -3 dB, the clips' own sound at -12 dB, music at -20 dB and -26 dB with the extra dip, within 1.5 dB;
  each track silent before its start and after its end; the picture stream unchanged.

## Also
- The job view now carries warnings, shown under "Done".
- Guides updated (INSTALL_ClipPilot_7_1_Mac.pdf and INSTALL_ClipPilot_7_1_Windows.pdf).

## NOT checked
Real voice-over and music (only generated tones), the timeline lanes in any editing program, a real Windows PC (everything is tested on Linux), and loudness
standards (there is no loudness normalisation yet).
