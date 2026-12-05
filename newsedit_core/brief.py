"""Brief: read what is said in a clip, PROPOSE the key statement and a short summary. A person confirms; nothing is applied silently.

    python -m newsedit_core brief CLIP.mp4 [--story "one line: what viewers must take away"]
    python -m newsedit_core brief CLIP.mp4 --range 324s-370.5s [--out check.txt]     print the words of a range with times, to check by ear

Prints the proposed statement range (with sentence ends), the transcript of it, a summary and how sure it is. Paste the range
into the screen's Statement box (CLIP=IN-OUT) or pass it to autocut with --statement.

Local by default: the speech comes from the local model in words.py (no account, no network after the one-time model download).
For Tamil set NEWSEDIT_WORD_LANG=ta and, if the PC can take it, NEWSEDIT_WORD_MODEL=small: the default "base" model is weak on Tamil.
The summary is extractive (the most representative sentences of the statement) and needs nothing else.

OPTIONAL online summary, OFF unless you set NEWSEDIT_BRIEF_ONLINE=1 and ANTHROPIC_API_KEY: the TEXT of the proposed statement (no
picture, no sound) is sent to the Anthropic API for a two-line summary. If your newsroom does not allow transcripts to leave the
building, leave it off. This path has not been run against the real service.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.request
from collections import Counter

import numpy as np

SENTENCE_END = re.compile(r"[.!?\u0964\u2026]+[\"')\]]*$")        # . ! ? Devanagari danda, ellipsis
MAX_GAP = 2.0               # seconds of silence that still counts as the same speech
SENTENCE_GAP = 0.8          # a pause this long after a word also ends a sentence (the model often drops punctuation)
MIN_WORDS_PER_SECOND = 1.0  # below this it is not someone talking to camera (noise, murmur)
MIN_SPAN = 8.0              # shortest speech worth proposing


def read_audio(path: str, start: float = 0.0, seconds: float | None = None) -> np.ndarray:
    """Mono 16 kHz float32 of the clip's sound (or a part of it)."""
    cmd = [shutil.which("ffmpeg") or "ffmpeg", "-nostdin", "-v", "error"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    if seconds:
        cmd += ["-t", f"{seconds:.3f}"]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, timeout=1800).stdout
    return np.frombuffer(raw, dtype="<f4").astype(np.float32)


def transcribe_clip(path: str, chunk_seconds: float = 300.0, transcribe=None, audio=None) -> list:
    """All words of the clip with times in seconds from its start. Long clips are read in chunks to keep memory small."""
    from . import words
    transcribe = transcribe or words.transcribe_audio
    if audio is None:
        audio = read_audio(path)
    out, step = [], int(chunk_seconds * words.SAMPLE_RATE)
    for off in range(0, max(1, audio.size), step):
        t0 = off / words.SAMPLE_RATE
        for w in transcribe(audio[off:off + step]):
            out.append(words.Word(w.start + t0, w.end + t0, w.text, w.probability))
    return out


def speech_spans(ws: list) -> list[list]:
    """Words grouped into continuous speech (gaps up to MAX_GAP)."""
    spans: list[list] = []
    for w in sorted(ws, key=lambda x: x.start):
        if spans and w.start - spans[-1][-1].end <= MAX_GAP:
            spans[-1].append(w)
        else:
            spans.append([w])
    return spans


def sentence_ends(ws: list) -> list[float]:
    """Seconds where a sentence ends: after a word with closing punctuation, or before a pause of SENTENCE_GAP or more."""
    ends = []
    for i, w in enumerate(ws):
        nxt = ws[i + 1].start if i + 1 < len(ws) else None
        if SENTENCE_END.search(w.text) or (nxt is not None and nxt - w.end >= SENTENCE_GAP):
            ends.append(round(w.end, 2))
    if ws and (not ends or ends[-1] < ws[-1].end - 1e-6):
        ends.append(round(ws[-1].end, 2))                      # the end of the speech is the end of a sentence
    return ends


def _terms(text: str) -> set[str]:
    from .editorial import tokens
    return tokens(text)


def propose(ws: list, story: str = "", min_span: float = MIN_SPAN) -> dict | None:
    """The speech span most likely to be the statement: many words, spoken at talking pace, a match with the story line if given.
    -> {start, end, sentence_ends, transcript, confidence, why} or None when nobody is talking long enough."""
    terms = _terms(story)
    best, best_score = None, 0.0
    for sp in speech_spans(ws):
        dur = sp[-1].end - sp[0].start
        if dur < min_span or len(sp) / dur < MIN_WORDS_PER_SECOND:
            continue
        overlap = (len(terms & _terms(" ".join(w.text for w in sp))) / max(1, min(len(terms), 3))) if terms else 0.0
        score = len(sp) * (1.0 + 0.5 * min(1.0, overlap))
        if score > best_score:
            best, best_score = sp, score
    if best is None:
        return None
    probs = [w.probability for w in best]
    mean_p = float(np.mean(probs)) if probs else 0.0
    conf = "high" if mean_p >= 0.75 else "medium" if mean_p >= 0.5 else "low"
    return {"start": round(best[0].start, 2), "end": round(best[-1].end, 2), "sentence_ends": sentence_ends(best),
            "transcript": " ".join(w.text for w in best), "confidence": conf, "mean_word_probability": round(mean_p, 2),
            "why": f"{len(best)} words in {best[-1].end - best[0].start:.0f} s of continuous speech, the most in the clip"
                   + (", matching your story line" if terms and len(terms & _terms(" ".join(w.text for w in best))) else "")}


def summarise_local(transcript: str, sentences: int = 2) -> str:
    """The most representative sentences of the transcript (word-frequency score), in their original order. Plain extraction."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?\u0964])\s+", transcript) if p.strip()]
    if len(parts) <= sentences:
        return " ".join(parts) or transcript.strip()
    freq = Counter(w for p in parts for w in _terms(p))
    scored = sorted(range(len(parts)), key=lambda i: -sum(freq[w] for w in _terms(parts[i])) / max(1, len(_terms(parts[i])) ** 0.5))
    return " ".join(parts[i] for i in sorted(scored[:sentences]))


def summarise_online(transcript: str, story: str = "") -> str | None:
    """Optional. Only when NEWSEDIT_BRIEF_ONLINE=1 and ANTHROPIC_API_KEY are set. Sends the TEXT only. Returns None on any failure."""
    if os.environ.get("NEWSEDIT_BRIEF_ONLINE") != "1" or not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    body = {"model": os.environ.get("NEWSEDIT_BRIEF_MODEL", "claude-sonnet-5-5"), "max_tokens": 300,
            "messages": [{"role": "user", "content": "Transcript of a statement in a TV news clip"
                          + (f" (story: {story})" if story else "") + ". Summarise in two short sentences, in English, "
                          "using only what is said; if the transcript looks garbled say so.\n\n" + transcript[:6000]}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", json.dumps(body).encode(),
                                 {"content-type": "application/json", "x-api-key": os.environ["ANTHROPIC_API_KEY"],
                                  "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip() or None
    except Exception:                                          # noqa: BLE001 - the local summary is the answer then
        return None


def make_brief(path: str, story: str = "", transcribe=None, audio=None) -> dict:
    ws = transcribe_clip(path, transcribe=transcribe, audio=audio)
    prop = propose(ws, story)
    if prop is None:
        return {"found": False, "words": len(ws),
                "why": "no stretch of continuous speech long enough was found" if ws else "no speech was recognised (or the speech model is not installed)"}
    online = summarise_online(prop["transcript"], story)
    prop.update({"found": True, "summary": online or summarise_local(prop["transcript"]), "summary_from": "online" if online else "local",
                 "range": f"{prop['start']}s-{prop['end']}s"})
    return prop


LOW_WORD = 0.5              # a word the model was less sure of than this is marked with a ? in the printout


def _secs(token: str) -> float:
    """'324', '324s', '5:24' or '1:05:24' -> seconds."""
    s = token.strip().lower()
    try:
        if ":" in s:
            parts = [float(x) for x in s.split(":")]
            if len(parts) > 3:
                raise ValueError
            sec = 0.0
            for x in parts:
                sec = sec * 60 + x
            return sec
        return float(s[:-1] if s.endswith("s") else s)
    except ValueError:
        raise ValueError(f"cannot read the time {token.strip()!r}: write seconds (324s or 324.5), minutes:seconds (5:24) or h:mm:ss") from None


def parse_range(text: str) -> tuple[float, float]:
    """'324s-370.5s' / '5:24-6:10' / '324 to 370' -> (start, end) in seconds."""
    parts = re.split(r"\s*(?:-|\u2013|\bto\b)\s*", text.strip(), maxsplit=1)
    if len(parts) != 2:
        raise ValueError(f"expected IN-OUT such as 324s-370.5s, got {text.strip()!r}")
    a, b = _secs(parts[0]), _secs(parts[1])
    if a < 0 or b <= a:
        raise ValueError(f"the range {text.strip()!r} must end after it starts")
    return a, b


def check_range(path: str, start: float, end: float, transcribe=None, audio=None) -> dict:
    """The words said between `start` and `end` of a clip, sentence by sentence with times, for a person to check against the sound.
    Words the model was unsure of are marked. Nothing here changes a cut.
    `audio` (tests) is the whole clip's sound; without it only the part around the range is read."""
    from . import words
    transcribe = transcribe or words.transcribe_audio
    off = 0.0
    if audio is None:
        off = max(0.0, start - 1.0)
        audio = read_audio(path, off, end + 1.0 - off)
    ws = [words.Word(w.start + off, w.end + off, w.text, w.probability) for w in transcribe(audio)]
    inside = [w for w in ws if start - 0.2 <= (w.start + w.end) / 2 <= end + 0.2]
    out = {"start": round(start, 2), "end": round(end, 2), "words": len(inside), "lines": [], "low_words": 0, "mean_word_probability": None,
           "confidence": None, "ends_on_sentence": None, "starts_after_a_pause": None, "text": ""}
    if not inside:
        return out
    ends = sentence_ends(ws)
    line, lines = [], []
    for i, w in enumerate(inside):
        line.append(w)
        nxt = inside[i + 1].start if i + 1 < len(inside) else None
        if i + 1 == len(inside) or SENTENCE_END.search(w.text) or (nxt is not None and nxt - w.end >= SENTENCE_GAP):
            lines.append(line)
            line = []
    low = 0
    for ln in lines:
        txt = []
        for w in ln:
            if w.probability < LOW_WORD:
                low += 1
                txt.append(w.text.strip() + "?")
            else:
                txt.append(w.text.strip())
        out["lines"].append({"from_s": round(ln[0].start, 2), "to_s": round(ln[-1].end, 2), "text": " ".join(txt)})
    mean_p = float(np.mean([w.probability for w in inside]))
    before = [w for w in ws if w.end <= inside[0].start + 1e-6]
    out.update({"low_words": low, "mean_word_probability": round(mean_p, 2),
                "confidence": "high" if mean_p >= 0.75 else "medium" if mean_p >= 0.5 else "low",
                "ends_on_sentence": any(abs(e - inside[-1].end) <= 0.6 for e in ends),
                "starts_after_a_pause": (not before) or inside[0].start - before[-1].end >= SENTENCE_GAP or bool(SENTENCE_END.search(before[-1].text)),
                "text": " ".join(x["text"] for x in out["lines"])})
    return out


def render_check(clip: str, r: dict) -> str:
    """The printout: header, the sentences with times, and what the person must listen for."""
    L = [f"STATEMENT CHECK: {clip}", f"Range {r['start']} s to {r['end']} s ({r['end'] - r['start']:.1f} s)", ""]
    if not r["lines"]:
        return "\n".join(L + ["No speech was recognised in this range (or the speech model is not installed). Listen to it yourself."])
    L.append(f"Model certainty: {r['confidence']} (mean {r['mean_word_probability']}); {r['low_words']} word(s) marked ? were doubtful.")
    L.append(f"Starts at the beginning of a sentence: {'yes' if r['starts_after_a_pause'] else 'NO - it may start in the middle of a sentence'}")
    L.append(f"Ends where a sentence ends: {'yes' if r['ends_on_sentence'] else 'NO - it may end in the middle of a sentence'}")
    L.append("")
    for x in r["lines"]:
        L.append(f"[{x['from_s']:.1f} - {x['to_s']:.1f}]  {x['text']}")
    L += ["", "Listen to the clip with this page in front of you:",
          "  [ ] the first sentence is what is said      [ ] the last sentence is what is said",
          "  [ ] names are right   [ ] numbers are right   [ ] places are right   [ ] the bite starts and ends on a full sentence",
          "Fix wrong words on paper. The words here are for checking, not for broadcast."]
    return "\n".join(L)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="brief", description="Propose the key statement of a clip (a person confirms it).")
    ap.add_argument("clip")
    ap.add_argument("--story", default="", help="one line: what viewers must take away (helps pick the statement)")
    ap.add_argument("--range", default=None, help="print the words of this range (IN-OUT, for example 324s-370.5s) with times, to check by ear")
    ap.add_argument("--out", default=None, help="with --range: also save the printout to this text file")
    a = ap.parse_args(argv)
    from . import words
    if not words.available():
        print("The speech model is not available: " + words.why_unavailable())
        return 2
    if a.range:
        try:
            s0, s1 = parse_range(a.range)
        except ValueError as e:
            print(f"error: {e}")
            return 2
        try:
            r = check_range(a.clip, s0, s1)
        finally:
            words.release()
        txt = render_check(a.clip, r)
        print(txt)
        if a.out:
            from pathlib import Path
            Path(a.out).write_text(txt + "\n", encoding="utf-8")
            print(f"\nSaved: {a.out}")
        return 0 if r["lines"] else 1
    try:
        b = make_brief(a.clip, a.story)
    finally:
        words.release()
    if not b["found"]:
        print("No statement proposed: " + b["why"])
        return 1
    print(f"Proposed statement: {b['range']}   confidence: {b['confidence']} (mean word probability {b['mean_word_probability']})")
    print("Why:", b["why"])
    print("Sentence ends (s):", ", ".join(str(x) for x in b["sentence_ends"]))
    print("Summary (" + b["summary_from"] + "):", b["summary"])
    print("\nTranscript:\n" + b["transcript"])
    if b["confidence"] != "high":
        print("\nCheck the transcript against the audio before using this range: the model was not sure.")
    print(f"\nTo print it with times and doubtful words marked, for checking by ear:\n  python -m newsedit_core brief {a.clip} --range {b['range']} --out check.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
