from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, asdict
from fractions import Fraction


@dataclass(frozen=True)
class ProjectConfig:
    """House settings. Changing any value changes the cache key."""
    fps: Fraction = Fraction(25)      # confirmed project rate
    audio_rate: int = 48000
    audio_channels: int = 2
    gop: int = 25                     # one second, closed GOP
    crf: int = 16
    preset: str = "veryfast"
    proxy_height: int = 360
    proxy_crf: int = 30
    sync_rate: int = 8000             # mono audio for sync analysis
    version: int = 1                  # bump when the conform recipe changes

    def settings_hash(self) -> str:
        d = asdict(self)
        d["fps"] = f"{self.fps.numerator}/{self.fps.denominator}"
        blob = json.dumps(d, sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()[:8]

    @property
    def fps_arg(self) -> str:
        return f"{self.fps.numerator}/{self.fps.denominator}"


@dataclass(frozen=True)
class RenderProfile:
    """Output settings for finished programmes."""
    crf: int = 18
    preset: str = "fast"
    gop: int = 25
    audio_bitrate: str = "256k"
    audio_fade_ms: float = 5.0        # tiny fade at every real cut, prevents clicks
    chunk_frames: int = 750           # video is encoded in pieces of at most 30 s at 25 fps
    workers: int | None = None        # parallel pieces; None = half the CPU cores
    sample_rate: int = 48000
    stall_seconds: float = 120.0      # kill an ffmpeg that shows no progress for this long (0 = off)
    smart: bool = False               # stream-copy untouched whole GOPs, re-encode only around cuts (see render.py)
    smart_min_copy_frames: int = 50   # copy a run only if it is at least this long; shorter runs are just encoded
    loudness_target: float | None = -23.0   # integrated LUFS to normalise the programme to (EBU R128 = -23, ATSC A/85 = -24); None = off
    loudness_peak: float = -1.5       # true-peak ceiling in dBTP; a margin under the -1 dBTP playout limit for the AAC encode
    loudness_lra: float = 15.0        # loudness range allowed before loudnorm leaves its linear (no compression) mode


@dataclass(frozen=True)
class VerifyProfile:
    """What a file must satisfy before it may go to playout. Set these to your playout spec."""
    target_lufs: float = -23.0        # EBU R128 programme loudness
    loudness_tolerance: float = 1.0   # LU either side of the target
    max_true_peak_db: float = -1.0    # dBTP
    loudness_severity: str = "fail"   # "fail" blocks delivery, "warn" only reports
    max_silence_seconds: float = 3.0  # any silent gap this long or longer is dead air
    silence_db: float = -50.0
    max_black_seconds: float = 1.0    # any black run this long or longer is a fault
    black_pixel_threshold: float = 0.98
    clip_peak_db: float = -0.1        # sample peak at or above this ...
    clip_min_samples: int = 3         # ... on at least this many samples counts as clipping
    av_tolerance_frames: int = 2      # allowed audio/video length difference


@dataclass(frozen=True)
class DeliveryProfile:
    """How files are put into the playout folder."""
    retries: int = 3                  # extra attempts after the first, with doubling waits
    retry_delay: float = 2.0          # seconds before the first retry
    copy_chunk: int = 8 * 1024 * 1024
    free_space_margin: int = 256 * 1024 * 1024
    readback_hash: bool = True        # read the copy back and compare its hash
    overwrite: bool = False           # replace a different file that already has this name
    stale_temp_hours: float = 12.0    # leftover temporary copies older than this are removed


@dataclass(frozen=True)
class XDCAMProfile:
    """Broadcast delivery format: XDCAM HD422 50 Mbps, 1080i25 top field first, MXF (OP-1a).
    Confirmed by the user against Final Cut Pro exports and a MediaInfo of a file the playout accepts:
    1 video stream (4:2:2@High, 50 Mb/s, 1920x1080, 25 fps) and 8 audio streams, each ONE channel of 48 kHz 24-bit PCM.

    Audio depends on where the clip goes next (user's rule):
      "pcr"  clip goes to the production control room: stereo, unmixed. Track 1 = left, track 2 = right.
      "mcr"  clip goes straight from the edit to master control: one mixed mono track. Track 1 = mono mix.
    Tracks beyond those are written silent so the file always has `audio_tracks` mono streams like the playout's files.
    What the playout wants on the unused tracks (silence, or something else) is an assumption: confirm it."""
    width: int = 1920
    height: int = 1080
    fps: int = 25
    field_order: str = "tff"          # top field first
    pix_fmt: str = "yuv422p"
    bitrate: str = "50M"              # constant, minrate = maxrate = bitrate
    bufsize: str = "36M"
    gop: int = 12
    bframes: int = 2
    audio_codec: str = "pcm_s24le"    # 24-bit, as in the playout's files
    audio_rate: int = 48000
    audio_tracks: int = 8             # separate mono audio streams, as in the playout's files
    audio_mode: str = "pcr"           # "pcr" (stereo L/R on tracks 1 and 2) or "mcr" (mono mix on track 1)
    container: str = "mxf"
    bitrate_tolerance: float = 0.05   # accepted spread of the measured video bit rate, as a fraction
    timeout_factor: float = 25.0      # seconds allowed per second of programme (software MPEG-2 4:2:2)
    min_timeout: float = 300.0
    stall_seconds: float = 120.0      # kill ffmpeg if it makes no progress for this long (0 = off)
