"""Synthetic footage for comparing Auto Shots / Story Order / One Block (V5.4 against V6).

No video is needed: each clip is a list of shots, and every shot carries the numbers the picture probe would have measured
(fingerprint, brightness, sharpness) and the motion probe (mean luma change between frames). The scenarios are the ten
situations asked for in the V6 brief. The same data feeds the baseline snapshot, the unit tests and compare_v54_v6.py.
"""
from __future__ import annotations

import hashlib
from fractions import Fraction

from newsedit_core.autocut import Material

FPS = Fraction(25)


def sig(n) -> int:
    """A reproducible 64-bit fingerprint for 'picture n'. Different n are unrelated pictures (about 32 bits apart)."""
    return int.from_bytes(hashlib.sha256(f"pic{n}".encode()).digest()[:8], "big")


def near(s: int, bits: int, offset: int = 0) -> int:
    """The same picture with `bits` fingerprint bits changed (a slightly different frame or angle). Different offsets change
    different bits, so two variants of one picture are further from each other than from the original."""
    for i in range(bits):
        s ^= 1 << ((i * 5 + offset) % 64)
    return s


def shot(dur, pic, luma=120.0, sharp=9.0, motion=3.0):
    return {"dur": dur, "sig": pic, "luma": luma, "sharp": sharp, "motion": motion}


class Footage:
    def __init__(self, clips: dict[str, list[dict]]):
        self.clips = clips
        self.table: dict[str, list[tuple[float, float, dict]]] = {}
        for name, shots in clips.items():
            t, rows = 0.0, []
            for sh in shots:
                rows.append((t, t + sh["dur"], sh))
                t += sh["dur"]
            self.table[name] = rows

    def materials(self) -> list[Material]:
        out = []
        for name, rows in self.table.items():
            scenes = [(int(round(a * 25)), int(round(b * 25))) for a, b, _ in rows]
            out.append(Material(name, FPS, scenes[-1][1], scenes))
        return out

    def _find(self, material, s, e):
        mid = (s + e) / 2
        for a, b, sh in self.table[material.source]:
            if a <= mid < b:
                return sh
        return self.table[material.source][-1][2]

    def probe(self, material, s, e):
        sh = self._find(material, s, e)
        return (sh["sig"], sh["luma"], sh["sharp"])

    def motion(self, material, s, e):
        return self._find(material, s, e)["motion"]


def _frames(sec) -> int:
    return int(round(sec * 25))


def scenarios() -> list[dict]:
    S = []

    # 1. several camera angles of the same subject (9 bits from the first, about 18 from each other: similar, not duplicates) plus other footage
    base = sig("subject")
    S.append(dict(name="01 multiple angles of one subject", secs=20, quality="use", keeps={},
                  footage=Footage({"cam_a": [shot(12, base), shot(10, sig("street"))],
                                   "cam_b": [shot(12, near(base, 9)), shot(10, sig("crowd"))],
                                   "cam_c": [shot(12, near(base, 9, 2)), shot(10, sig("hall"))]})))
    # 2. near-duplicate shots (a few bits apart)
    S.append(dict(name="02 near-duplicate shots", secs=14, quality="use", keeps={},
                  footage=Footage({"a": [shot(8, sig("d1")), shot(8, near(sig("d1"), 3)), shot(8, sig("d2")), shot(8, near(sig("d2"), 5)),
                                         shot(8, sig("d3")), shot(8, sig("d4"))]})))
    # 3. blurred and badly exposed footage among good footage
    poor = {"a": [shot(8, sig("p1")), shot(8, sig("p2"), luma=12, sharp=8), shot(8, sig("p3"), sharp=1.0),
                  shot(8, sig("p4"), luma=250), shot(8, sig("p5")), shot(8, sig("p6")), shot(8, sig("p7")), shot(8, sig("p8"))]}
    S.append(dict(name="03 blurred and poorly exposed (quality use)", secs=20, quality="use", keeps={}, footage=Footage(poor)))
    S.append(dict(name="03b blurred and poorly exposed (quality skip)", secs=20, quality="skip", keeps={}, footage=Footage(poor)))
    # 4. several locations
    S.append(dict(name="04 several locations", secs=24, quality="use", keeps={},
                  footage=Footage({"harbour": [shot(10, sig("h1"), luma=150), shot(10, sig("h2"), luma=155)],
                                   "market": [shot(10, sig("m1"), luma=90), shot(10, sig("m2"), luma=95)],
                                   "office": [shot(10, sig("o1"), luma=110), shot(10, sig("o2"), luma=115)],
                                   "street": [shot(10, sig("s1"), luma=60), shot(10, sig("s2"), luma=65)]})))
    # 5. long static shots
    S.append(dict(name="05 long static shots", secs=20, quality="use", keeps={},
                  footage=Footage({"a": [shot(30, sig("st1"), motion=0.1), shot(30, sig("st2"), motion=0.2), shot(9, sig("mv1"), motion=6.0),
                                         shot(9, sig("mv2"), motion=7.0)]})))
    # 6. short action shots
    S.append(dict(name="06 short action shots", secs=20, quality="use", keeps={},
                  footage=Footage({"a": [shot(4, sig(f"act{i}"), motion=8.0) for i in range(12)]})))
    # 7. important story footage with lower technical quality (protected)
    S.append(dict(name="07 important footage, lower quality (protected)", secs=20, quality="skip", keeps={"a": [(_frames(8), _frames(16))]},
                  footage=Footage({"a": [shot(8, sig("e1")), shot(8, sig("e2"), luma=14, sharp=1.2), shot(8, sig("e3")), shot(8, sig("e4")),
                                         shot(8, sig("e5")), shot(8, sig("e6")), shot(8, sig("e7"))]})))
    # 8. insufficient footage for the length asked
    S.append(dict(name="08 insufficient footage", secs=40, quality="use", keeps={},
                  footage=Footage({"a": [shot(8, sig("i1")), shot(8, sig("i2")), shot(8, sig("i3"))]})))
    # 9. excess footage
    S.append(dict(name="09 excess footage", secs=15, quality="use", keeps={},
                  footage=Footage({"a": [shot(14, sig(f"x{i}")) for i in range(6)], "b": [shot(14, sig(f"y{i}")) for i in range(6)]})))
    # 10. mixed footage with chronological sequences (two interviews' worth of events, in order)
    S.append(dict(name="10 mixed chronological", secs=30, quality="use", keeps={"a": [(_frames(10), _frames(16))]},
                  footage=Footage({"a": [shot(10, sig("c1"), motion=2), shot(6, sig("c2"), motion=5), shot(14, sig("c3"), motion=0.2, luma=20),
                                         shot(9, sig("c4"), motion=4)],
                                   "b": [shot(12, sig("c5"), motion=3), shot(12, near(sig("c1"), 4), motion=3), shot(10, sig("c6"), luma=240, motion=2)]})))
    return S
