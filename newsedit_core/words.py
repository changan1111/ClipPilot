"""Speech timing from a small local Whisper model: when each word starts and ends. Nothing else is taken from the model.

Everything is local and open-source (faster-whisper, MIT; OpenAI Whisper weights, MIT). There is no API key and no account, and
after the one-time model download nothing goes over the network. The model is light on purpose: the "base" size, int8, on the CPU,
loaded only when a plan has doubtful cuts to look at, and released again afterwards.

Used by editintel.refine_with_words: a camera switch that could only be placed during speech is moved into the nearest gap between
words. If the model or the library is missing, nothing breaks: the cut keeps its flag for a person to look at.

Settings (environment): NEWSEDIT_WORDS=off switches it off; NEWSEDIT_WORD_MODEL (tiny, base, small; default base);
NEWSEDIT_WORD_LANG (for example ta for Tamil; default: detect); NEWSEDIT_MODELS (folder for the model files);
NEWSEDIT_WORD_THREADS (CPU threads; default 4).
"""
from __future__ import annotations

import gc
import importlib.util
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
DEFAULT_MODEL = "base"
ALLOWED_MODELS = ("tiny", "base", "small")                 # light models only; the larger ones are deliberately not offered
ALLOWED_LICENCES = ("mit", "apache-2.0", "bsd-3-clause", "bsd-2-clause")
MIN_WORD_PROBABILITY = 0.2

_lock = threading.Lock()
_model = None
_model_key = None


class WordsError(Exception):
    pass


class ModelLicenceError(WordsError):
    """The model's own card does not show a permissive licence: it is removed and not used."""


@dataclass(frozen=True)
class Word:
    start: float          # seconds from the start of the audio given
    end: float
    text: str
    probability: float


def enabled() -> bool:
    return os.environ.get("NEWSEDIT_WORDS", "on").strip().lower() != "off"


def model_name() -> str:
    name = os.environ.get("NEWSEDIT_WORD_MODEL", DEFAULT_MODEL).strip().lower()
    if name not in ALLOWED_MODELS:
        raise WordsError(f"NEWSEDIT_WORD_MODEL must be one of {', '.join(ALLOWED_MODELS)} (light models only), not {name!r}")
    return name


def models_dir() -> Path:
    return Path(os.environ.get("NEWSEDIT_MODELS") or (Path(__file__).resolve().parent.parent / "models"))


def model_path(name: str | None = None) -> Path:
    return models_dir() / f"faster-whisper-{name or model_name()}"


def library_present() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def model_present(name: str | None = None) -> bool:
    return (model_path(name) / "model.bin").is_file()


def available() -> bool:
    """Switched on, the library installed and the model downloaded and licence-checked."""
    try:
        return enabled() and library_present() and model_present()
    except WordsError:
        return False


def why_unavailable() -> str:
    if not enabled():
        return "speech timing is switched off (NEWSEDIT_WORDS=off)"
    if not library_present():
        return "the speech-timing library (faster-whisper) is not installed"
    try:
        if not model_present():
            return f"the speech-timing model ({model_name()}) is not downloaded"
    except WordsError as e:
        return str(e)
    return ""


# --- the licence gate ---------------------------------------------------------------------------------------

def card_licence(readme_text: str) -> str | None:
    """The `license:` value from a model card's front matter, lower case, or None."""
    m = re.match(r"\A---\s*\n(.*?)\n---", readme_text, re.S)
    if not m:
        return None
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        if k.strip().lower() == "license":
            return v.strip().strip("'\"").lower() or None
    return None


def check_model_licence(folder: Path) -> str:
    """Refuse a model whose own card does not show a permissive licence. -> the licence found."""
    card = folder / "README.md"
    lic = card_licence(card.read_text(encoding="utf-8", errors="replace")) if card.is_file() else None
    if lic not in ALLOWED_LICENCES:
        raise ModelLicenceError(f"the model card in {folder.name} shows licence {lic!r}, not one of {', '.join(ALLOWED_LICENCES)}: "
                                "the model is not used")
    (folder / "LICENCE_CHECK.txt").write_text(f"model card licence: {lic}\nchecked by newsedit_core.words.check_model_licence\n",
                                              encoding="utf-8")
    return lic


def fetch_model(name: str | None = None, download=None) -> Path:
    """Download the model once (public repository, no token), check its licence, and keep it on disk. Needs the internet this one time.
    `download(repo_id, local_dir)` is replaceable for tests."""
    name = name or model_name()
    if name not in ALLOWED_MODELS:
        raise WordsError(f"only the light models are offered: {', '.join(ALLOWED_MODELS)}")
    dest = model_path(name)
    if model_present(name):
        check_model_licence(dest)
        return dest
    if download is None:
        def download(repo_id, local_dir):
            from huggingface_hub import snapshot_download
            snapshot_download(repo_id=repo_id, local_dir=local_dir, token=False)
    old = os.environ.pop("HF_HUB_OFFLINE", None)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        download(f"Systran/faster-whisper-{name}", str(dest))
    finally:
        if old is not None:
            os.environ["HF_HUB_OFFLINE"] = old
    try:
        check_model_licence(dest)
    except WordsError:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    if not model_present(name):
        raise WordsError(f"the download of the {name} model did not give a model file")
    return dest


# --- running the model --------------------------------------------------------------------------------------

def _load():
    global _model, _model_key
    name = model_name()
    key = (name, str(models_dir()))
    with _lock:
        if _model is not None and _model_key == key:
            return _model
        if not library_present():
            raise WordsError(why_unavailable())
        if not model_present(name):
            raise WordsError(why_unavailable())
        check_model_licence(model_path(name))
        os.environ.setdefault("HF_HUB_OFFLINE", "1")             # the model is on disk: never go looking on the internet
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        from faster_whisper import WhisperModel
        _model = WhisperModel(str(model_path(name)), device="cpu", compute_type="int8", local_files_only=True,
                              cpu_threads=int(os.environ.get("NEWSEDIT_WORD_THREADS", "4")))
        _model_key = key
        return _model


def release() -> None:
    """Let go of the model (and its memory) when the plan is done."""
    global _model, _model_key
    with _lock:
        _model, _model_key = None, None
    gc.collect()


def transcribe_audio(audio: np.ndarray, prompt: str | None = None) -> list[Word]:
    """Words, with times in seconds from the start of `audio` (float32 mono at 16 kHz). The speech detector bundled with the library
    is deliberately NOT used: its licence has not been settled for this project."""
    if audio.size < SAMPLE_RATE // 4:
        return []
    model = _load()
    segments, _ = model.transcribe(audio, language=os.environ.get("NEWSEDIT_WORD_LANG") or None, beam_size=1, temperature=0.0,
                                   word_timestamps=True, vad_filter=False, condition_on_previous_text=False,
                                   initial_prompt=prompt)
    out = []
    for seg in segments:
        for w in seg.words or []:
            if w.end > w.start and (w.probability is None or w.probability >= MIN_WORD_PROBABILITY):
                out.append(Word(float(w.start), float(w.end), str(w.word).strip(), float(w.probability or 0.0)))
    return out


def extract_window(mc, cam: str, cache_root, first_frame: int, end_frame: int) -> np.ndarray:
    """The camera's own sound for timeline frames [first_frame, end_frame), as float32 mono at 16 kHz, placed with its sync offset."""
    s = mc.sources[cam]
    clip = Path(cache_root) / s.key / "conformed.mov"
    if not clip.is_file():
        raise WordsError(f"no conformed clip for {cam!r} in the cache ({clip})")
    fps = float(mc.fps)
    start_s = first_frame / fps + s.offset_samples / mc.sample_rate
    dur = (end_frame - first_frame) / fps
    pad = max(0.0, -start_s)                                     # the window starts before the camera's sound does
    ff = shutil.which("ffmpeg") or "ffmpeg"
    cmd = [ff, "-v", "error", "-ss", f"{max(0.0, start_s):.3f}", "-t", f"{max(0.0, dur - pad):.3f}", "-i", str(clip), "-vn", "-ac", "1",
           "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, check=True, timeout=120).stdout
    except (subprocess.SubprocessError, OSError) as e:
        raise WordsError(f"could not read the sound of {cam!r}: {e}") from None
    x = np.frombuffer(raw, dtype="<f4").astype(np.float32)
    return np.concatenate([np.zeros(int(round(pad * SAMPLE_RATE)), dtype=np.float32), x]) if pad else x


def make_refiner(mc, cache_root, transcribe=None, limit: int | None = None):
    """The `refine` hook for multicam_rules.audio_follow: for cuts that fell during speech, find the gaps between words around them.
    `transcribe(audio) -> [Word]` is replaceable for tests. Returns a function (runs, records, ok, min_f, max_f, fps) -> (runs, records, stats)."""
    from .editintel import refine_with_words
    transcribe = transcribe or transcribe_audio
    lim = int(os.environ.get("NEWSEDIT_WORD_LIMIT", "12")) if limit is None else limit

    def words_for(cam_before, cam_after, f0, f1):
        spans = []
        for cam in dict.fromkeys((cam_before, cam_after)):
            audio = extract_window(mc, cam, cache_root, f0, f1)
            t0 = f0 / float(mc.fps)
            spans += [(t0 + w.start, t0 + w.end) for w in transcribe(audio)]
        return spans

    def refine(runs, records, ok, min_f, max_f, fps):
        return refine_with_words(runs, records, fps, ok, min_f, max_f, words_for, limit=lim)
    return refine


def main() -> int:
    """`python -m newsedit_core.words`: download the speech model once (needs the internet), check its licence, say what happened in one
    line. Used by Mac/INSTALL_AND_START.command; a failure here never stops the install."""
    try:
        path = fetch_model()
    except WordsError as e:
        print(f"speech timing not installed: {e}")
        return 1
    except Exception as e:                                       # noqa: BLE001 - no internet, disk full, ...
        print(f"speech timing not installed: the model could not be downloaded ({type(e).__name__}); "
              "check the internet connection and run Mac/INSTALL_AND_START.command again")
        return 1
    print(f"speech model ready: {path.name} (its licence was checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
