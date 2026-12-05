# NEWS EDIT STRONG V5

Core's engine (stages 1 to 13 below, unchanged) plus the operator-side strengths of V3. Start with INSTALL.md (the installation and full workflow guide), then the V5 section just below; the stage notes after it are Core's own.

Project rate: 25 fps. Needs Python 3.11+, ffmpeg/ffprobe on PATH, and numpy (`pip install -r requirements.txt`).

## Why was this cut made? (Interview, editing intelligence stage 1)

Every shot of an interview plan has a reason, evidence, a confidence (0 to 1) and a review flag. The plan message shows a one-line
summary ("checks: ..."); the full log is `info["decisions"]` in the job result, and the `interview` command writes it next to the edit
list as `<edit list>.decisions.json`.

How the interview cut is decided now:
- each microphone is compared with its own normal speaking level, so a hot mic cannot win just because it is hot;
- the wide camera's microphone does not vote; the wide shot is shown when nobody speaks;
- a switch is moved into the nearest pause (within 0.8 s) and lands about 0.12 s before the next person starts;
- a switch while the same person keeps speaking is a cutaway from the longest-shot rule (12 s) and is marked as such;
- a cut during speech, or a shot with confidence under 0.55, is flagged for a person to look at.

Same input gives the same log. Only measurements of each camera's own sound are used: no model and no network.

Auto Shots, One Block and Story Order get the same kind of log from an independent check of the finished plan (`cutaudit.py`): for
every piece a reason, the brightness and sharpness behind it, a confidence and a review flag (too dark, blown out, blurred, looks
like another shot, footage used twice); for the whole plan the length against what was asked, how much of the material was used,
and the shots that were left out and why. The `autocut` command writes it as `<edit list>.decisions.json`. The check reports; it
does not change the plan.

### Speech timing (optional, light, local)

When a camera switch can only fall during speech, a small local Whisper model (base size, int8, on the CPU) is asked for the words
around it and the switch is moved into the nearest gap between words, just before the next word. The model is loaded only when such a
cut exists and released afterwards. There is no API key and no account; the model is downloaded once by Mac/INSTALL_AND_START.command and
its own licence is checked then (only MIT, Apache 2.0 or BSD are kept). If it is not installed, or switched off with
`NEWSEDIT_WORDS=off` or the checkbox on the Interview form, the cut keeps its review flag and the plan says why.
Other settings (environment): NEWSEDIT_WORD_MODEL (tiny, base, small), NEWSEDIT_WORD_LANG (for example `ta`), NEWSEDIT_WORD_LIMIT
(most cuts looked at per plan, default 12), NEWSEDIT_WORD_THREADS (default 4), NEWSEDIT_MODELS (folder for the model files).

### Rules for long answers

A speaker's answer longer than the longest shot (12 s) is broken by a short cutaway (3 s) to the listener's close camera, then back to
the speaker. The wide camera's microphone never decides who is speaking, and the wide shot is not used as the cutaway. If the close
microphones show speech for under 40% of the programme (silent, dead, or far too quiet), audio-follow cannot tell the speakers apart
and the cut is a rotation instead, with a note saying so.

### Editors' verdicts

On the plan preview every piece can be tapped: the screen shows why it is there, its confidence and any doubts, and the editor taps
"Looks right" or "Wrong" (or marks all the unflagged pieces right). Flagged pieces have a red outline. Verdicts are stored per job and
piece with the confidence and reason from the stored plan; an admin reads the real acceptance rate per mode and confidence band at
`/api/feedback/summary`.

See THIRD_PARTY_LICENSES.md for the licence policy and the list of components.

## V5 at a glance: what came from where
| Strength | From | Where |
|---|---|---|
| Exact timebase, conform, GCC-PHAT sync, smart render, R128 verify, atomic delivery, SQLite job queue, XDCAM PCR/MCR, multicam rules, QC watch | Core | stages 1 to 13 |
| One-double-click launchers, Dock app, first-run setup, update | V3 | `*.command`, `NewsEditStrong.py`, `init` |
| Local logins, disable, instant revoke, offline-cache control | V3 (manage_users), rebuilt on Core's database | `users` command |
| Self-signed HTTPS, "will not start open on the network" | V3 | `serve --https`, `tls.py`, `startup_problems` |
| One editor on this Mac with no sign-in | V3, hardened | `local_open` (localhost only, Host-header guard) |
| Doctor with FIX lines | V3, on top of Core's preflight | `doctor` (also proves a real XDCAM MXF encode) |
| Drop clips by name, paste paths, Mac file chooser, per-clip "keep 10-25" | V3, tightened | `intake.py`, Media panel |
| Planned-pieces strip, use-or-skip flagged shots, "send exactly this plan" | V3 | `Preview plan` (job kind `autoplan`) |
| Wide shot every N seconds in interviews | V3 | `--wide-every 20 --wide-len 4`, off by default |
| `smb://` folder URLs become `/Volumes/...` | V3 | `intake.norm_folder` |
| **QC one file now** (check one named file, pass = to playout) | V3, rebuilt on Core's checks | QC panel, `POST /api/qc/file`, `StageWatcher.check_file` |
| **Open in Final Cut Pro** (a finished timeline opens by itself on the server Mac, plus a button) | V3 | `intake.open_file`, `POST /api/timelines/<name>/open` |

### Quick start (Mac)
1. Double-click **Mac/SETUP.command** (installs ffmpeg through Homebrew if you agree, makes a private Python environment, runs the doctor).
2. Double-click **Mac/START_LOCAL.command**. The browser opens on `http://127.0.0.1:8765`. No sign-in, this Mac only.
3. Drop clips on the Media panel (or Option+Command+C in Finder, then Command+V on the page, or **+ Add clips**). Pick a mode tile, press **Preview plan**, then **Send exactly this plan to playout**, or the normal button for a fresh cut.

Newsroom server: **Mac/START_NETWORK_SERVER.command** (asks for the first login, serves HTTPS, refuses to start otherwise). **Mac/MANAGE_USERS.command** adds, disables or revokes logins.

### Command line
    python3 NewsEditStrong.py                       # same as START_LOCAL
    python3 NewsEditStrong.py --network             # same as START_NETWORK_SERVER
    python3 NewsEditStrong.py --doctor
    python3 NewsEditStrong.py users add NAME --role admin     # list / passwd / remove / disable / enable / revoke / unrevoke / offline-list / offline-clear
    python3 NewsEditStrong.py interview a.mp4 b.mp4 c.mp4 --wide 3 --wide-every 20 --wide-len 4 --out edl.json

### New settings keys
`https`, `cert_dir`, `behind_proxy`, `local_open`, `open_role`, `scan_clips`. `init` writes a working file; `newsedit.web.example.json` shows the rest.

### QC one file now, and Final Cut Pro opening
- **QC one file now** sits in the QC panel (shown when `stage_dir` and the playout folder are set). Pick a file from the stage folder list, paste a path, or use **Choose file** (only on the server Mac). It runs the same checks and hand-over as the QC watch, including the planned-length check, and works with the watch switched off. A file in the stage folder is moved to the playout, like an export; a file anywhere else (a media folder) is copied and left where it is. The result appears in the QC list.
- **Open in Final Cut Pro**: when a timeline job finishes, it opens in Final Cut Pro by itself, as in V3, and each finished timeline also has an **Open in Final Cut Pro** button. This works only for a browser on the server Mac (the file opens on that Mac's screen); a browser on another machine still gets **Download timeline**.

### Safety rules kept from Core, and added
- The browser never chooses where a file is written. Folders (`dest`, `stage_dir`) come from the settings file only. V3's folder picker was left out on purpose.
- Dropped names and pasted paths are accepted only if they are media files inside `media_roots`.
- The Mac file chooser opens on the server's own screen, so it is offered only to a browser on that machine.
- `local_open` is refused for any host other than 127.0.0.1, localhost and ::1, and a request whose Host header is some other name gets 403 (DNS rebinding).
- Network mode without a login or without HTTPS (or `behind_proxy`) does not start.
- Revoking a person ends their open sessions immediately and deletes their offline password copy.
- A plan preview makes no file and registers no planned length.

### Differences from V3 you will notice
V3 needed only ffmpeg; V5 needs Python 3.11+ and numpy (SETUP handles it). The shot-quality, sync and delivery logic is Core's, so cuts will not match V3 shot for shot.

### Tests
`python3 run_tests.py` runs Core's suite plus `tests/test_v4.py`, `tests/test_v4_wide.py` and `tests/test_v4_qc_fcp.py` (405 tests, about 5 minutes).

### Not verified (read this)
Everything was tested on Linux with ffmpeg 6.1 (the Final Cut Pro open is tested with the macOS `open` call mocked). Not yet tried: the `.command` files and the Dock app on macOS, Spotlight name lookup (`mdfind`), the `osascript` file chooser, the browser UI by eye (the code passes a syntax check and structure tests only), a real NAS or playout share, and Final Cut Pro opening the timeline.

---

## Try it (Core's command line)
    python run_tests.py                                   # builds small test clips and checks everything
    python -m newsedit_core probe clip.mp4                # what the file really is
    python -m newsedit_core conform clip.mp4 --cache ./cache
    python -m newsedit_core analyze clip.mp4 --cache ./cache      # scene cuts, black, silence, thumbnails
    python -m newsedit_core sync reference.mp4 target.wav --cache ./cache [--review review.json]
    python -m newsedit_core plan clip.mp4 --keep "00:00:02:00-00:00:09:12, 15s-20s" --out edl.json
    python -m newsedit_core plan clip.mp4 --cut "5s-8s" --out edl.json      # or say what to remove
    python -m newsedit_core render edl.json out.mp4 --cache ./cache [--smart]
    python -m newsedit_core verify out.mp4 --edl edl.json         # exit 0 = pass, 1 = fail
    python -m newsedit_core deliver out.mp4 /mnt/playout --staging ./staging --edl edl.json
    python -m newsedit_core autocut a.mp4 b.mp4 --mode auto|block|story_order --dur 50 [--buffer] [--keep name=RANGES] [--quality skip] [--seed N] --out edl.json
    python -m newsedit_core interview cam1.mp4 cam2.mp4 [--recorder R.wav] [--wide 2] [--pattern "1:6, W:4, 2:5"] [--insync] [--accept-sync] [--dur 60] --out edl.json
    python -m newsedit_core fcpxml edl.json out.fcpxml [--event NAME --project NAME] [--interlaced]   # Final Cut Pro X project
    python -m newsedit_core pending --staging ./staging           # verified files waiting for the destination
    python -m newsedit_core flush --staging ./staging             # deliver them now (exit 3 if any still wait)

## Stage 1: foundation
timebase (exact time), probe (flags variable frame rate), fingerprint, conform (25 fps constant, 48 kHz,
proxy, sync audio, atomic cache), proc (timeouts, process-tree kill).

## Stage 2: analysis and sync
- analyze.py  scene cuts, black and silence as exact frame numbers + timecode, thumbnails, cached in analysis.json
- sync.py     GCC-PHAT audio sync. lag > 0 means the target is later than the reference.
              Returns lag in seconds and frames, how far off the frame grid it is, and a confidence
              ratio (main peak / strongest competing peak). Below 3.0 it is marked needs_review
              and the top candidates are returned for an editor to choose from.

The 3.0 threshold is a starting value. Calibrate it on real footage.

## Stage 3: plan and render
- plan.py    the edit list (EDL): exact frame ranges [in, out), where `out` is the first frame NOT kept.
             Ranges are read from timecode (00:00:12:05), seconds (12.5s) or frames (f300), separated by commas
             or new lines. Can also be built from "cut" ranges or from analyze() scenes. Saved as JSON, atomically.
- render.py  video is cut from the conformed masters into pieces (default max 30 s), encoded in parallel
             with identical closed-GOP settings, and joined without re-encoding. Audio is built once with
             sample-exact cuts and a 5 ms fade at each cut, and encoded once (AAC) in the final pass.
             The output is checked (frame count, even spacing, 25 fps, audio length) before it replaces
             any existing file. A plain-text QC report is written beside it (name.qc.txt).
             Can be cancelled (threading.Event) and reports progress.

## Stage 4: verify and deliver
- verify.py   `verify(path, expected_frames)` returns named checks (pass / warn / fail) and measured numbers:
              readable, structure (25 fps constant, 48 kHz audio), length against the plan, audio vs video length,
              full decode of video and audio (any decoder error fails, decoded frame count must match), black runs,
              dead air, EBU R128 loudness and true peak, clipping. A bad file is a failed check, never an exception.
              Limits live in `VerifyProfile` (config.py). Defaults: -23 LUFS +/- 1 LU, true peak <= -1 dBTP,
              silence >= 3 s, black >= 1 s. Set these to your playout spec. `loudness_severity="warn"` reports
              loudness without blocking.
- deliver.py  `deliver(src, dest_dir, staging_dir=...)`: verify first (a failed file never touches the destination),
              copy to a hidden `.deliver-*.part` file in the destination folder, compare the hash of the copy read
              back, then one atomic rename. The QC sidecar (`name.qc.txt`, stage 3 report plus verification) follows.
              If the destination cannot be reached after retries (down, full, bad write), the verified file is kept
              in the staging folder and reported as `waiting`; `flush` delivers it later and re-checks its hash first.
              The destination folder is never created (a missing folder usually means an unmounted share).
              A different file with the same name is refused unless `DeliveryProfile(overwrite=True)`;
              the identical file already in place counts as delivered, so reruns are safe.
              Leftover `.deliver-*.part` files older than 12 h are removed. Set playout to ignore hidden files.

## Stage 5: queue, watchdog, preflight
    python -m newsedit_core preflight --cache C --staging S --dest /mnt/playout --db ./newsedit.db --ntp pool.ntp.org
    python -m newsedit_core submit programme --edl edl.json --out out/a.mp4 --cache C --dest /mnt/playout --staging S
    python -m newsedit_core worker --db ./newsedit.db --workers 1 [--once] [--log log.jsonl]
    python -m newsedit_core jobs list | show ID | cancel ID | health   [--db ./newsedit.db]
- jobs.py     SQLite (WAL) job store, journal and runner. States: queued, running, done, waiting (verified and staged,
              destination down), failed, cancelled. Job kinds: programme (render, verify, deliver), render, verify, deliver.
              Retries with doubling delay; verification failures, bad plans and unknown settings are not retried.
              A restart puts running jobs back (a job that keeps killing the process is failed after max attempts).
              Finished steps are not repeated, and a render re-encodes only the pieces that were not finished
              (kept in the work folder, named by their content). Token limits (`cpu`, `net`) stop jobs oversubscribing
              the encoder or the share. A disk-space check runs before each render. Waiting deliveries are retried
              every flush_interval. Stopping the worker puts running jobs back without using an attempt.
              One worker per database (OS file lock, released automatically if the process dies). JSON log lines.
- proc.py     watchdog: ffmpeg's -progress file must keep changing; if not for `RenderProfile.stall_seconds` (120) it is
              killed with its whole process tree. Cancel and timeout kill the tree as before.
- preflight.py ffmpeg build (encoders, filters), a real test encode and decode, Python and numpy, folders writable with
              free space, SQLite WAL usable (fails on network shares), clock against an NTP server if given.
              The playout folder is never created.

## Stage 6: auth, API, UI, history
    cp newsedit.web.example.json newsedit.web.json      # edit it
    python -m newsedit_core auth hash-password          # for breakglass_hash
    python -m newsedit_core serve --config newsedit.web.json   # web UI + API + job runner in one process
    python -m newsedit_core auth audit --db ./newsedit.db
Run it behind an HTTPS reverse proxy and list the proxy in `trusted_proxies`; the proxy must set X-Forwarded-For
(append the real client address) and X-Forwarded-Proto, and pass Host unchanged. Turn off proxy response buffering
for /api/stream.
- auth.py     Supabase email+password sign-in (GoTrue REST). A successful sign-in also stores a salted scrypt hash that
              expires (`cached_login_days`); it is used ONLY when Supabase is unreachable, and deleted when Supabase
              rejects the password. One break-glass local admin from the config (1 h session, every use audited).
              Sessions: random token, only its hash is stored, HttpOnly SameSite=Strict cookie (Secure behind HTTPS).
              Rate limits live in SQLite (login failures per account and per IP, job submits per user).
              Audit table: logins, failures, break-glass use, job submit and cancel.
- web.py      stdlib HTTP server. Every change needs a same-site Origin (or Sec-Fetch-Site) and JSON; strict CSP with no
              inline script or style; forwarded headers believed only from trusted proxies; clips only from `media_roots`
              (symlinks resolved); playout, cache, staging and output folders come from the config, never the client.
              API: /api/login, logout, me, clips, jobs (list, submit, one, cancel), history, stream (Server-Sent Events),
              audit (admin), health (no login).
- ui/         plain HTML, CSS and JS: sign in, pick a clip, keep or cut parts, live job list with cancel, history.
              Editors see their own jobs; admins can see everyone's.
- jobs.py     new job kind `edit` (conform, plan, render, verify, deliver) is what the UI submits.

## Stage 7: smart render
    python -m newsedit_core render edl.json out.mp4 --cache ./cache --smart      # CLI
    "render": {"smart": true}                                                  # in a job's payload
    "smart_render": true                                                       # in newsedit.web.json (server decision)
Off by default. With `RenderProfile(smart=True)` the whole GOPs that an edit leaves untouched are stream-copied from the
conformed master; only the partial GOPs at each cut are re-encoded. Copying is I/O speed, so the saving grows with how
much of each clip is kept, and the copied part is the master itself (CRF 16) rather than a second generation.
- How it works (render.py): the masters from conform have a keyframe every 25 frames (closed GOPs). Each kept segment
  is split into: head (encoded) + whole GOPs from the first keyframe to the last keyframe (copied) + tail (encoded). Cuts
  that fall on a keyframe need no encoding at all. Runs shorter than `smart_min_copy_frames` (50) are simply encoded.
  The real keyframe positions are read from each master, not assumed.
- The re-encoded edges use the masters' own preset (conform's `preset`), not the render preset, because pieces joined by
  stream copy must carry identical H.264 parameter sets. With the render preset ("fast") the PPS differs from the master's.
  The audio is built and encoded exactly as before, so it is not affected.
- Safety: smart render checks, and if any check fails it does a normal full render instead and says why in the QC report
  (`Smart render   : not used (...)`) and in `RenderResult.smart_note`. Checks: render GOP equals the project GOP; every
  master starts on a keyframe, has keyframes no further apart than the GOP, a packet count that matches its length, and
  an encoder tag confirming closed GOPs; every piece has byte-identical SPS/PPS; the joined video decodes with no
  messages; plus the usual frame count, spacing, rate and audio checks. A cancel is still a cancel, not a fallback.
- The result reports `copied_frames`, and the job result records it. Verification and delivery (stage 4) run on the
  output exactly as before.
- Tests: tests/test_smart.py checks that every output frame is the planned frame (each test frame carries its number),
  that smart and normal output show the same pictures and the same audio, cuts on and off keyframes, 29.97 fps, every
  fallback path, and a full programme job.
- Not measured yet: the real speed-up on your footage and storage. Try it on real clips before turning on `smart_render`.

## Stage 8: sound from a separate clip, with waveform confirmation of the sync
The editor can now take the sound from a separate clip (a recorder's WAV, another camera) and line it up with the
picture. The automatic match is shown for confirmation, and when it is not trustworthy the editor must look at the waveforms.
- **Audio source in the edit list** (plan.py): a segment may name another source for its sound (`audio_source`), with
  `audio_shift_samples` measured in that clip. Convention as in sync.py: offset > 0 means the sound clip's content happens
  later than the picture's. Edit lists without the key load and save exactly as before. An audio-only source cannot carry
  picture. Render refuses, with a plain message and no retries, a sound clip that does not cover the picture at that offset.
- **Audio-only conform** (audioclip.py): WAV/MP3 clips are conformed to 48 kHz PCM plus an 8 kHz sync copy, cached like any
  clip. `conform_for_audio` sends a clip with picture the normal way.
- **Sync review** (syncreview.py): `sync_review(reference, target)` returns JSON: best offset and its confidence, the
  competing candidates, how much of the picture the sound covers, a waveform overview of both clips, and a suggested
  place to look. `window_peaks()` gives a finer waveform for any stretch (zoom). Clips over 15 minutes are refused.
- **Jobs** (jobs.py): kind `sync` runs the analysis in the queue (conform both clips, correlate) and returns the review
  data. Kind `edit` accepts `audio` and `audio_lag_ms`; the lag must be given explicitly, never assumed.
- **Web** (web.py, ui/): `POST /api/sync` starts a check; `GET /api/jobs/<id>` returns the review for a finished one;
  `GET /api/jobs/<id>/wave?clip=reference|target&start=&dur=&n=` returns waveform windows (owner or admin only; server
  file paths never leave the server). `POST /api/jobs` accepts `audio` and `audio_lag_ms` (a number, within 2 minutes;
  both clips must be in the media folders). The audit log records the sound clip and offset used.
- **The screen**: pick a sound clip, press Check sync. A confident match is shown with its confidence and is already
  confirmed; a low-confidence match comes up unconfirmed with "LOW CONFIDENCE", the candidate matches as buttons, an
  overview of both clips (sound clip drawn at the chosen offset), a zoomed view you can move by clicking the overview,
  nudge buttons (1 frame, 10 ms, 1 ms) and an offset box. Any change to a low-confidence match clears the confirmation,
  and the edit cannot be sent until the "waveforms line up" box is ticked.
- Tests: tests/test_syncedit.py (edit list, audio-only conform, review data, rendering with the separate sound checked
  by correlating the result with the picture's own sound), tests/test_syncedit_web.py (endpoints, guards, a full edit
  delivered with the separate sound, an offset the sound cannot cover), tests/waveform.test.js (the drawing maths, run
  with Node from the Python tests; skipped if Node is not installed).
- Not checked: the screen itself has not been looked at in a real browser here. The JavaScript is syntax-checked and its
  drawing maths is tested, but click behaviour, layout and canvas rendering need a quick try in the browsers you use.
- Limits to know: the server cannot tell whether the browser really showed the review, so `audio_lag_ms` is trusted as the
  editor's decision (it is bounds-checked and logged). One sound clip per edit, one offset for the whole edit.

## Stage 9a: XDCAM HD422 broadcast delivery
    python -m newsedit_core xdcam programme.mp4 programme.mxf          # encode the broadcast file
    python -m newsedit_core verify programme.mxf --xdcam --edl edl.json
    python -m newsedit_core deliver programme.mxf /mnt/playout --xdcam --staging ./staging --edl edl.json
The house spec is taken from NEWS EDIT PRO V3 and lives in `XDCAMProfile` (config.py): MPEG-2 4:2:2, 1920x1080, 25 fps interlaced
top field first, 50 Mbps constant (bufsize 36M, GOP 12, 2 B-frames), 8 mono tracks of PCM 24-bit 48 kHz (see "XDCAM audio" below), in MXF OP-1a. Confirm each value against
your playout's delivery spec.
- xdcam.py   `to_xdcam()` encodes the finished programme to a temporary name in the destination folder and renames it only when the
             encode finished with the same frame count, so a half-written or wrong file never looks finished. Stall watchdog and
             cancel work as elsewhere. `check_spec()` reads the real stream parameters (container, codec, size, pixel format,
             field order, bit rate, audio codec/rate/channels) and returns named pass/fail checks.
- verify / deliver take `xdcam=XDCAMProfile()`. The spec checks are added to the usual decode, loudness, black and silence checks,
  so a file that is not to spec is refused before it reaches playout. Without `xdcam` nothing changes.
- Tests: tests/test_xdcam.py (11 tests: real encode checked with ffprobe, wrong bit rate/fields/audio each caught, plain mp4 refused,
  playout untouched on failure, existing output survives a failed encode, CLI).
- Playout spec confirmed by the user: MXF, XDCAM HD422 50 Mbps, 1920x1080, 25i. Audio matches a MediaInfo of a file the playout accepts (see below). Top field first is the broadcast
  norm for 1080i25 and was not stated separately; confirm it with the playout.
- Known limits: the programme is rendered to H.264/AAC first and then encoded to MXF, so the picture and AAC sound pass through one
  extra generation. A later step can encode straight from the masters and write PCM sound directly. Not tried against a real playout system: confirm the MXF is accepted.

## Stage 9b: multicam foundation (several synced cameras on one timeline)
multicam.py. The timeline is the reference clip's own time. Each other source has ONE offset in audio samples (sync.py's convention:
offset > 0 = its content happens later than on the reference). A camera's frame for timeline frame t is `t + round(offset in frames)`.
The sound always comes from one source (a recorder, or one camera) at its exact sample offset, so picture is placed to the nearest
frame while the sound is never moved by that rounding.
- `MultiCam` holds the sources, offsets, confirmation state and the decisions (which camera is on air for which timeline frames,
  origin "auto", "pattern" or "manual"). Saved atomically as JSON (`MultiCam.save/load`, version 1).
- `sync_sources(reference, {id: conform_result})` runs the existing sync review once per source (offset, confidence, candidates,
  waveform overview). `apply_sync()` stores it: a confident match is confirmed at once, a doubtful one is not.
- `set_offset()` is the editor's choice. For a source that was not confidently matched it clears the confirmation until `confirm()`.
  `compile()` refuses any camera or sound source that is not confirmed.
- `compile(decisions)` makes an ordinary EDL (version 1, unchanged format). Nothing in render, verify, deliver, jobs or the web changed;
  old edit lists load exactly as before. Decisions are checked first: sorted, no overlaps, each camera has picture for the whole range,
  the sound source covers the whole programme.
- Tests: tests/test_multicam.py (9 tests). Four synthetic sources (reference camera, one that started later, one 0.83 s early, a
  sound-only recorder) are synced; a programme cut across the cameras is rendered and every output frame is checked to be the planned
  camera at the planned moment, and the sound is checked to line up with the timeline.
- Not yet: audio-follow, patterns, manual overrides (next), the job kind and web screen for multicam, thumbnails.

## Stage 9c: audio-follow, patterns and manual overrides
multicam_rules.py. Rules choose which camera is on air; both obey `ShotRules` (min 2 s, max 12 s by default; max must be at least twice
min) and use only cameras that are confirmed and have picture for the frames in question.
- `audio_follow()` shows the camera whose own microphone is loudest. Loudness comes from each camera's 8 kHz sync audio in the cache,
  placed on the timeline through the camera's offset (`envelopes_from_cache`). A camera takes over only if it is `switch_db` (6 dB)
  louder than the current one for `hold_seconds` (0.4 s), so brief interjections and small differences do not cut. If every
  camera is quieter than `silence_db`, the `wide` camera is shown (if set), otherwise the current shot stays.
- `pattern()` repeats a rhythm such as `[("A", 4), ("B", 3), ("C", 3)]` seconds. Each step must respect the shot limits. A camera that
  cannot cover its turn gives it to the next camera in the pattern that can, then to `wide`; frames nobody can cover are noted.
- Shot limits (both rules): a run shorter than the minimum joins a neighbour that can cover it; a run longer than the maximum is cut into
  pieces that alternate with the most active other camera. Anything that cannot be satisfied is reported in `RuleResult.notes`.
- Manual overrides: `mc.override(a, b, camera)` puts a camera on air for timeline frames [a, b), `mc.clear_override(a, b)` gives
  them back. Overrides are stored separately from the rules' choices, so running a rule again keeps them. `mc.effective()` is what goes on
  air: overrides exactly as set, the rules' choices trimmed around them; a leftover piece shorter than the minimum takes a neighbour's
  camera (never changing a manual shot). `mc.compile()` uses `effective()`.
- `run_audio_follow(mc, cache_root, rules)` and `run_pattern(mc, steps, rules)` do the work and store the result in the project.
  Project files from stage 9b still load.
- Tests: tests/test_multicam_rules.py (22 tests; the rules on synthetic loudness, plus real clips with tone bursts to check that
  loudness is placed through the camera offsets).
- Not yet: the job kind, command line and web screen for multicam (the code is reachable from Python only), thumbnails, tuning of the
  default thresholds on real interviews. The 6 dB / 0.4 s / 2 s / 12 s defaults are starting values, like the sync threshold of 3.0.

## Stage 10: FCPXML export
    python -m newsedit_core fcpxml edl.json programme.fcpxml
    export_fcpxml(edl, path)   /   export_multicam(mc, path)       # from Python
fcpxml.py writes the edit list as FCPXML 1.10: one `asset-clip` per segment on the spine, pointing at the ORIGINAL files (probed
from the paths in the edit list, or supplied with `media=`). Every time is an exact rational number of seconds built from the
frame number (`N/25s`, `N*1001/30000s` at 29.97, drop-frame flag set), so no cut can land off the frame grid.
- Sound from another source (recorder, other camera, or shifted own sound): the picture clip's own sound is switched off and the
  sound is a connected clip on lane -1 at its exact sample position (`samples/48000s`). Segments whose sound continues without a
  break (many camera cuts over one recorder) become ONE connected clip, not a cut at every camera change.
- Multicam: `export_multicam(mc, path)` exports the finished cuts (rules plus manual overrides) through `mc.compile()`, so an
  unconfirmed source is refused exactly as for rendering.
- Refused with a plain message, nothing written: original file missing, a sound-only clip used for picture, sound that would start
  before its clip. The file is written atomically.
- Not written: transitions, effects, colour, multicam clips with angles, source timecode (assets start at 0).
- Tests: tests/test_fcpxml.py (15 tests: exact times at 25 and 29.97 fps, originals referenced, sample-exact sound, run merging
  and breaks, multicam with an override, refusals, escaping, CLI).
- NOT checked: the file has not been opened in Final Cut Pro, DaVinci Resolve or Premiere. The structure and the arithmetic are
  tested; whether each editor accepts it (in particular the switched-off picture sound, `audio-channel-source active="0"`) is not.
  Import one export in each editor you deliver to before relying on it. Originals with a different native rate or variable frame
  rate are conformed by the editor, so their frame numbers match the conformed masters only if the editor conforms by time.

## Not built yet
Scene thumbnails in the screens, hardware encode/decode, drag-and-drop / paste-path / Finder intake of clips (clips come from the server's media folders), Mac notifications, the Mac launcher scripts and the HTTPS certificate script (run behind a reverse proxy), the planned-pieces strip, the 'use or skip dark shots?' prompt after analysis (the choice is made in the form), frozen-picture detection, a web screen for the reviewable multicam path
(per-camera waveform confirmation and single-shot fixes are the MultiCam library only), V3's "wide shot every 20 seconds" rule, and
the parity gate against V3 (see "Open items").

## XDCAM in the job queue and web (stage 10a)
    python -m newsedit_core submit programme --edl edl.json --out out/a.mp4 --cache C --dest /mnt/playout --staging S --xdcam
    "xdcam_delivery": true          # in newsedit.web.json (server decision; the browser cannot turn it on or off)
A job payload with `"xdcam": true` (or a dict of `XDCAMProfile` settings; unknown names are refused and not retried) renders as
before, then encodes the MXF once per job (a retry reuses a finished encode), then verifies it against the spec and delivers it as
`name.mxf` with the render report plus the spec checks in `name.qc.txt`. Works for `programme`, `edit` (what the web submits),
`verify` and `deliver` jobs. The MXF is made in the job's work folder, so it needs free space there (about 22 GB per hour of
programme); the work folder is removed when the job finishes, and a verified file whose destination is down waits in staging as
before. Without the setting nothing changes. Tests: tests/test_xdcam_jobs.py (7).
Still not tried against a real playout system.

## XDCAM audio: PCR and MCR (stage 10b)
From the MediaInfo of a file the playout accepts (written by Final Cut Pro 12.4): MXF OP-1a, 1 video stream (MPEG-2 4:2:2@High,
50 Mb/s, 1920x1080, 25 fps) and **8 audio streams, each one channel of 48 kHz 24-bit PCM**. The encoder now writes exactly that
(it used to write one 16-bit stereo stream). Which tracks carry what depends on where the clip goes next, the user's rule:
- `pcr` (default): to the production control room, stereo and unmixed. Track 1 = left, track 2 = right.
- `mcr`: straight from the edit to master control, one mixed mono track. Track 1 = (left + right) / 2.
- Tracks 3 to 8 (PCR) or 2 to 8 (MCR) are written silent. ASSUMPTION: confirm with the playout that silence is what they want there.
Set it per job with `"xdcam": {"audio_mode": "mcr"}`, or in the web screen: with `"xdcam_delivery": true` the form shows "Goes to"
(PCR / MCR; `xdcam_audio_mode` in the config is the default). The choice is recorded in the audit log.
- `check_spec` now requires the track count, 24-bit PCM, 48 kHz and ONE channel per track, and the MPEG-2 profile 4:2:2.
- Verification listens the way the file is heard: PCR = track 1 and 2 as left and right, MCR = track 1 on both sides (dual mono).
  Loudness, dead-air and clipping checks use that, so a clip is not judged on its left channel alone. A mono mix on both speakers
  reads 3 dB louder than the same track measured as a single channel: if the MCR's loudness meter measures differently, say so.
- Not written: the MXF timecode tracks ("MXF TC / SMPTE TC") that Final Cut Pro's files carry (ffmpeg writes a start timecode of
  00:00:00:00 only); CustomMatrix quantiser tables. Check that your playout does not require them.
- Tests: tests/test_xdcam.py (15) and tests/test_xdcam_jobs.py (12): left-only test signal proves L/R land on track 1/2 in PCR and
  the -6 dB mono mix lands on track 1 in MCR, all other tracks silent.

## Stage 11: V3's cut modes, ported (autocut.py, shotprobe.py)
    python -m newsedit_core autocut clip1.mp4 clip2.mp4 --mode auto --dur 50 --seed 1 --out edl.json
Each mode makes an ordinary edit list (render, verify, deliver, FCPXML work on it as before). Rules and numbers are V3's
(planning.py, core.py): shot minimum 3 s, maximum 4 s, buffer 10 s, scene threshold 0.30 (analyze), pieces skip the first 0.2 s of a
shot (Auto Shots) or start 0.15 s in (Story Order), dark below 25, blown out above 235, blurred below 3.0, duplicate = fingerprints
within 8 of 64 bits, SHORT = material up to 1.2 x the length asked, PLENTY = at least 2.5 x.
- **Auto Shots**: three cases by how much material there is. SHORT uses all of it; SCARCE makes one longer piece per shot; PLENTY
  makes 3-4 s pieces interleaved across the shots. Never repeats a spot. Flagged (dark, blown, blurred) shots stay in with
  `--quality use` (default) and are left out with `skip` unless the good material would run short. Keep ranges go first, whole.
  V3 shuffles at random; here `--seed` makes the same material give the same cut. Without it every run differs, as in V3.
- **One Block**: cut at every shot change, every shot at full length, opening and end included. The cuts are kept as separate pieces
  (`"shot_cuts": true` in the edit list, which lets touching pieces of one clip stand), so FCPXML shows one clip per shot to trim.
- **Story Order**: all shots in order, each trimmed in proportion to fill the time; never shuffled.
- The shot probe (brightness, sharpness, fingerprint, from the proxy) is cached next to the clip in `shotprobes.json`.
- **V3 quirks kept on purpose** (so output can be compared with V3's; say if you want any changed):
  1. Pieces are whole seconds, so a plan can come out short of the length asked (SHORT case: 27 s for 30 s asked when material is
     thin) or a little over (Story Order never goes below the shot minimum). The command line prints a note when it is off by over 1 s.
  2. Story Order protects a shot only if it lies wholly inside a keep range; a range that only overlaps a shot does not protect it.
  3. Shots shorter than the minimum are dropped, not merged into a neighbour (Auto Shots and Story Order).
  4. If no shot is usable the first clip is used whole.
  5. Auto Shots with only a keep range and no usable shots returns nothing usable (V3 returns "block" before it looks at keeps).
- Also fixed: every error the command line caught (for example `plan` with a missing option) used to crash with `UnboundLocalError`
  instead of printing a message, because of a local import in the job commands.
- Tests: tests/test_autocut.py (35): unit tests on made-up shot lists with a fake probe, plus real footage through conform,
  analyze, the real probe, the command line and a render.
- Not done: Auto Shots / One Block / Story Order in the job queue and web screen; V3's interview multicam as a mode.

## Stage 12: automatic cuts in the job queue and the web screen
Job kinds `autocut` (auto shots, one block, story order over several clips) and `interview` (multicam), submitted by
`POST /api/auto` and the new **Automatic cut** form in the web screen (Chrome). Both go on through the same render, XDCAM MXF,
verify and deliver steps as an ordinary edit, including the PCR / MCR choice. The edit list is made once per job and reused on a
retry or restart (Auto Shots is random; a job's own id is its seed, so a re-run of the same job gives the same cut).
- Web form: choose the mode, tick the clips (in the order listed), length ("50" or "1:30"), optional 10 s buffer, quality, protected
  parts (one line each: `clip name = IN-OUT`). Interview adds: wide camera, optional sound recorder, pattern (`1:6, W:4, 2:5`; empty =
  follow the loudest mic), "cameras started together", "cut even if the audio cannot be matched". Every field is checked on the
  server (clips must be in the media folders, 1 to 20 clips, 2 to 8 cameras, length 1 s to 1 h, pattern readable, wide camera real).
- `interview` (interview.py, command `interview`): cameras are synced against the first one (the reference); a camera that cannot be
  matched with confidence STOPS the job with "Could not match the audio of: ..." unless the editor ticks the accept box (it is then
  cut as if it started with the reference). Sound comes from the recorder if one is given, otherwise from the first camera.
  Different from V3: stage 9's shot limits (2-12 s) and loudness switch (6 dB, 0.4 s) rule the audio-follow, and the wide camera is
  shown while nobody speaks instead of V3's wide-every-20-seconds.
- FCPXML: `--interlaced` marks the timeline 1080i (upper field first, `FFVideoFormat1080i50` for 1920x1080 at 25) so Final Cut Pro
  opens it as "1080i HD, 25i" instead of progressive. Not opened in Final Cut Pro here.
- Tests: tests/test_stage11b.py (15) plus all earlier suites: 330 tests, all pass (about 4 minutes: `python run_tests.py`).

## Stage 13: V3's timeline and QC-watch workflow
V3's main flow, now in the web screen: plan a story, get a Final Cut Pro timeline, finish it there, export into the stage folder,
QC checks it and hands it to the playout.
- **Names**: `"story_names": true` names every story `DDMMYY_SLUG_HHMM` (naming.py, V3's rule; a slug that already starts with a date
  keeps it). What the editor types in "Name on air" becomes the slug.
- **Make timeline for Final Cut Pro** (button in the Automatic cut form, job kind `timeline`): same plan as the render path, written as
  FCPXML in `timeline_dir` (default `<output_root>/timelines`) and offered as **Download timeline** in the jobs list
  (`GET /api/timelines/NAME.fcpxml`, login needed). The timeline is 1080i25 (upper field first), pieces are numbered `01_name`,
  `02_name` ..., picture clips have the dialogue audio role, and the optional reference layer connects the whole first clip under
  the first piece, sound muted (V3's rules). The planned length is remembered under the story name.
  NOTE: the FCPXML points at the media by path. The editor's Mac must see the clips at the same path as the server (a shared
  volume mounted at the same place), or Final Cut Pro will ask to relink.
- **QC watch** (stagewatch.py): set `stage_dir` (and the playout `dest`) in the server config; an admin switches it on in the screen
  (or `"qc_watch": true`). A file counts as finished when its size stops changing between two looks (every `qc_poll_seconds`).
  Then: length against the planned length for that story name (tolerance in seconds, default 3; an export named with a suffix still
  matches; no plan known = length not judged), then the normal verification (the XDCAM spec when XDCAM delivery is on, full decode,
  audio; LOUDNESS IS REPORTED BUT DOES NOT BLOCK an editor's export), then hand-over with `deliver` (atomic; if the playout is down
  the file waits in staging and is sent when it is back). A passing file is MOVED out of the stage folder, as in V3; a failing file
  stays with the reason in the QC panel and is not judged again until it changes. Events (CHECK, PASS, WAIT, FAIL) show in the screen.
- **Settings panel (admin)**: shortest and longest piece, buffer, quality and duplicate filters, QC tolerance, QC watch on/off, stored
  in the database and used by the next job (`GET/POST /api/settings`, audited). Folders (playout, stage, cache, staging) stay in the
  server config on purpose: the browser never decides where files are written.
- **Story queue**: in the form, **Add to queue** keeps a prepared story; **Send all** submits them one after another (stops at the first
  one the server refuses and says which).
- Tests: tests/test_v3gaps.py (20). With the earlier suites: see `python run_tests.py`.

## Open items (honest list)
1. **Parity gate against V3 (item 5): not done.** It needs your real clips and a definition of a pass. Auto Shots is random, so compare
   rules (shot lengths, no repeats, total length, shots skipped), not cut points; One Block and Story Order are deterministic.
2. **Browser test in Chrome: not done.** The web screen was checked through its HTTP interface and by syntax check of app.js, never
   in a real browser. Open it in Chrome and try each form once before editors use it.
3. **Playout:** no MXF has been tried on the real playout. Assumed, not confirmed: silence on the unused audio tracks, top field first,
   no MXF timecode tracks (Final Cut Pro's files have them).
4. **Final Cut Pro:** no FCPXML export has been opened in it. Try one (with `--interlaced`) before relying on it.
5. **V3 quirks kept on purpose** are listed under Stage 11; tell me which to change.
6. **QC watch and the timeline download** were tested with generated files and the HTTP interface, not with a real Final Cut Pro export
   or timeline import. Do one real round trip: Make timeline, open it in Final Cut Pro, export into the stage folder, watch the QC panel.
7. **Chrome:** the new panels (timeline button, queue, QC, settings) have not been opened in a real browser.


## V6: editorial intelligence for Auto Shots and Story Order
Auto Shots now chooses by a measured score (quality, uniqueness, continuity, duration; deterministic, every piece explained) and Story Order
reports warnings without changing the plan. V5.4's planner stays available (`--strategy v54`). One Block and everything else are unchanged.
Full description, scoring method, test results and limitations: `V6_NOTES.md`; side-by-side results: `V6_COMPARISON.md`.

V6.1 adds the ClipPilot logo to the web screen (see `V6_1_NOTES.md`).


## Product name
The name lives in `brand.json`. To rename: edit `name`, run `python3 APPLY_BRAND.py`, replace `newsedit_core/ui/logo.png`, rename this folder. See V7_5_NOTES.md.
