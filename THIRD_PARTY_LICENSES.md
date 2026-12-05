# Third-party components and licences

Policy for NEWS EDIT STRONG: every component and model must be open-source under a permissive licence (MIT, Apache 2.0, BSD)
that allows commercial use. Anything non-commercial, research-only, gated or unclear is not used. Licences below were checked
against the sources named; this is not legal advice, so have your legal team confirm before relying on it. Pin versions and
re-check the licence whenever a component or model is updated.

## In use: always installed
| Component | Used for | Licence | Notes |
|---|---|---|---|
| Python | runtime | PSF licence | |
| numpy | loudness, sync, level balancing, pause detection | BSD-3-Clause | as far as I know; confirm on the numpy repository |
| ffmpeg / ffprobe | decode, encode, scene, black and silence detection | LGPL or GPL, depending on the build | Not shipped in this folder; the Mac's own install (Homebrew) is used. Using it is free for commercial work; if you ever REDISTRIBUTE ffmpeg, check the build's licence |

## In use: optional speech timing (requirements-speech.txt, installed by INSTALL_AND_START.command; failure never stops the install)
Checked in November 2026 from each package's own PyPI metadata (versions as installed then):
| Component | Used for | Licence (declared by the package) |
|---|---|---|
| faster-whisper 1.2.1 | runs the Whisper model: word times | MIT |
| ctranslate2 4.9.1 | the engine under faster-whisper | MIT |
| onnxruntime 1.32.0 | a dependency of faster-whisper | MIT |
| huggingface-hub 2.5.0 | one-time model download | Apache-2.0 |
| tokenizers 0.23.3 | text pieces for Whisper | Apache Software License (classifier) |
| av (PyAV) 19.0.2 | a dependency of faster-whisper | BSD-3-Clause; its wheels carry FFmpeg libraries (LGPL/GPL build): installed by pip on the Mac, not redistributed by us |
| tqdm 4.70.1 | progress bars | MPL-2.0 AND MIT |
| Whisper model, "base" size by default ("tiny", "small" allowed; nothing larger is offered) | word times | The model card's own `license:` line is checked at download by `newsedit_core.words.check_model_licence`; only mit, apache-2.0 or bsd are kept, anything else is deleted and not used. The result is written to `models/.../LICENCE_CHECK.txt` |

Notes:
- The faster-whisper package contains a copy of Silero VAD (`silero_vad_v6.onnx`). It is NOT used: speech detection inside
  faster-whisper is switched off (`vad_filter=False`) because Silero's licence has not been settled for this project.
- The model files could not be downloaded in the environment where this was built, so the model card's licence has not been seen
  by me yet. The download step shows it on your Mac and refuses the model if it is not permissive.
- Everything runs on the server Mac, on the CPU, offline after the one-time download. No API key, no account, no network use while planning.

## Shot-size variety (V6.3, optional)
| Component | Use | Licence found |
|---|---|---|
| scikit-image 0.26 (and its dependencies scipy, networkx, imageio, tifffile, lazy-loader, packaging, pillow) | face detector (`skimage.feature.Cascade`) | BSD-3-Clause (its package metadata); installed by pip on the Mac, not redistributed by us |
| `lbpcascade_frontalface_opencv.xml`, shipped inside scikit-image | the detector's trained cascade | **Not confirmed by me.** The file has no licence header and I could not read scikit-image's per-file entry in the environment where this was built. It is an OpenCV-trained cascade distributed inside a BSD-3-Clause package. Check it before relying on it commercially; if you decide against it, remove `requirements-vision.txt` and shot-size variety switches itself off |

It runs on one frame per shot, on the CPU, offline. No model download, no account, no network.

## Planned (not in this version)
| Component | Planned use | Licence found | Status |
|---|---|---|---|
| MediaPipe Face Landmarker | mouth movement (who is speaking on camera) | Apache 2.0 (source headers and model pages) | not included yet; confirm the model card at the time |

## Checked and NOT used
| Component | Why not |
|---|---|
| Silero VAD | Sources conflict: some copies say MIT, while the badge and the PyPI page show CC BY-NC 4.0 (non-commercial). Not used until the official repository's LICENSE file settles it |
| TalkNet, Light-ASD | Code licence for TalkNet is MIT, but the terms of the trained weights are not confirmed; Light-ASD is unchecked |
| Groq and any cloud AI | Footage and audio must not leave the building |
| Whisper models larger than "small" | Not offered: the server has 16 GB and light models are the policy |
