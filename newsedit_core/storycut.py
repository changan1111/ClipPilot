"""Statement cut: picture opener, then a confirmed statement. One set of rules for any story.

The editor (or brief.py, which proposes and the editor confirms) names ONE range that carries the story's key spoken point.
Everything else is picture. Nothing here knows what kind of story it is (protest, fire, budget): only the length asked for,
the statement range, and the footage.

Rules (the numbers are StoryRules, one place, changeable per channel):
  1. Under `visual_only_below` seconds the statement is NOT used: picture only, for voiceover. plan_statement_cut returns None
     and the normal Auto Shots planner makes the cut.
  2. Up to `short_bite_below` seconds: one short bite (`short_bite_seconds`), the rest picture.
  3. Longer: `opener_seconds` of picture, then the statement for the rest of the time.
  4. The statement always ends where a sentence ends (when the sentence ends are known). Time is never added silently:
     the plan stays inside the length asked for, and when the next sentence end is within `max_over` seconds past it, the plan says
     so (stats["offer_longer"]) and a person re-runs with accept_over=True to take it.
  5. The statement is placed whole, never trimmed from inside, never repeated, and picture pieces never come from inside it.
  6. The picture opener comes from the normal planner (one piece per shot, no look-alike repeats), put BEFORE the statement.

Not done here: laying cutaway picture over continuous statement sound. That needs the render to take picture and sound from
different places (audio_source on a Segment exists, but nothing here uses it yet).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .plan import PlanError, Segment


@dataclass(frozen=True)
class StoryRules:
    visual_only_below: float = 30.0     # seconds: shorter cuts are picture only, for voiceover
    short_bite_below: float = 45.0      # seconds: shorter than this gets one short bite
    short_bite_seconds: float = 10.0
    opener_seconds: float = 5.0         # picture before the statement in a long cut
    min_bite_seconds: float = 5.0       # a statement shorter than this is not worth using
    max_over: float = 15.0              # the most a sentence end may run past the length asked, and then only after confirmation


@dataclass
class Statement:
    source: str                         # source id of the clip
    start: float                        # seconds in the clip
    end: float
    sentence_ends: list = field(default_factory=list)   # seconds in the clip where a sentence ends (sorted); empty = unknown


def _pick_end(st: Statement, budget: float, rules: StoryRules, accept_over: bool):
    """-> (end_seconds, mid_speech, offer_longer or None). Prefer the last sentence end inside the budget."""
    limit = st.start + budget
    ends = sorted(e for e in st.sentence_ends if st.start + rules.min_bite_seconds <= e <= st.end + 1e-6)
    if not ends:                                        # no sentence information: cut at the budget and say it may be mid-sentence
        return min(st.end, limit), True, None
    inside = [e for e in ends if e <= limit + 1e-6]
    over = next((e for e in ends if e > limit + 1e-6), None)
    offer = None
    if over is not None and over - limit <= rules.max_over + 1e-6:
        offer = {"ends_at": round(over, 2), "seconds_over": round(over - limit, 2)}
    if accept_over and offer:
        return over, False, None
    if inside:
        return inside[-1], False, offer
    # the first sentence is longer than the budget: nothing fits cleanly. Use it only if the editor accepted going over.
    if over is not None and accept_over:
        return over, False, None
    return min(st.end, limit), True, offer


def plan_statement_cut(mats, edit_seconds: float, statement: Statement, make_picture, rules: StoryRules | None = None,
                       accept_over: bool = False):
    """-> CutPlan, or None when the length is a picture-only length (the caller then plans picture as usual).

    `make_picture(edit_seconds, keeps) -> CutPlan` is the normal Auto Shots planner with everything but those two arguments fixed;
    it must place `keeps` ({source: [(in_frame, out_frame)]}) whole and never plan picture from inside them."""
    from .autocut import CutPlan, _fr
    rules = rules or StoryRules()
    if edit_seconds < rules.visual_only_below:
        return None
    fr = _fr(mats)
    mat = next((m for m in mats if m.source == statement.source), None)
    if mat is None:
        raise PlanError(f"the statement is in clip {statement.source!r}, which is not one of the clips")
    s0, s1 = max(0.0, statement.start), min(mat.seconds, statement.end)
    if s1 - s0 < rules.min_bite_seconds:
        raise PlanError(f"the statement is only {s1 - s0:.1f} s long; at least {rules.min_bite_seconds:.0f} s is needed")
    st = Statement(statement.source, s0, s1, list(statement.sentence_ends))

    if edit_seconds < rules.short_bite_below:
        budget = min(rules.short_bite_seconds, edit_seconds - 2)
    else:
        budget = edit_seconds - rules.opener_seconds
    end_s, mid_speech, offer = _pick_end(st, budget, rules, accept_over)
    a = fr.seconds_to_frames(s0, "round")
    b = fr.seconds_to_frames(end_s, "round")
    stmt_frames = b - a
    asked = fr.seconds_to_frames(edit_seconds, "round")
    over_taken = end_s > st.start + budget + 1e-6               # only reachable when the editor accepted the longer sentence end
    total_target = asked + (stmt_frames - fr.seconds_to_frames(budget, "round")) if over_taken else asked
    picture_frames = max(0, total_target - stmt_frames)
    picture_seconds = picture_frames / float(mat.fps)

    keeps = {st.source: [(a, b)]}
    inner = make_picture(int(math.ceil(picture_seconds + stmt_frames / float(mat.fps))), keeps)
    opener: list[Segment] = []
    for sg in inner.segments:                           # take the statement out wherever the planner put it, whatever it merged with
        if sg.source == st.source and sg.in_frame < b and sg.out_frame > a:
            if sg.in_frame < a:
                opener.append(Segment(sg.source, sg.in_frame, a, sg.audio_shift_samples, sg.audio_source))
            if sg.out_frame > b:
                opener.append(Segment(sg.source, b, sg.out_frame, sg.audio_shift_samples, sg.audio_source))
        else:
            opener.append(sg)
    diff = picture_frames - sum(s.length for s in opener)          # the planner works in whole seconds: settle the last frames
    if opener and diff:
        last = opener[-1]
        new_len = last.length + diff
        if new_len >= 1:
            opener[-1] = Segment(last.source, last.in_frame, last.in_frame + new_len, last.audio_shift_samples, last.audio_source)
            if opener[-1].out_frame > next(m.total_frames for m in mats if m.source == last.source):
                opener[-1] = last
    stmt = Segment(st.source, a, b)
    plan = CutPlan("STATEMENT", opener + [stmt], dict(inner.stats))
    plan.left_out = inner.left_out
    plan.decisions = list(inner.decisions)
    plan.stats.update({"strategy": "statement", "statement": {"source": st.source, "from_s": round(s0, 2), "to_s": round(end_s, 2)},
                       "picture_s": round(sum(s.length for s in opener) / float(mat.fps), 2),
                       "statement_s": round(stmt_frames / float(mat.fps), 2)})
    if mid_speech:
        plan.stats["mid_speech"] = True
        plan.warnings.append("The statement may end in the middle of a sentence (the sentence ends are not known). Check the end before use.")
    if offer:
        plan.stats["offer_longer"] = offer
        plan.warnings.append(f"The statement ends cleanly {offer['seconds_over']:.0f} s after the length asked for "
                             f"(at {offer['ends_at']:.1f} s in the clip). Run again with the longer end accepted if that is OK.")
    if over_taken:
        plan.stats["accepted_over_s"] = round(end_s - (st.start + budget), 2)
    return plan
