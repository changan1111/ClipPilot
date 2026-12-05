# NEWS EDIT PRO V6: Auto Shots and Story Order editorial improvement

V6 = V5.4 + a new editorial layer (built and tested as "V5.5", released as V6). Nothing was rebuilt. One Block, interview/multicam/audio-follow, FCPXML, XDCAM HD422, audio
processing, QC and delivery are byte-for-byte the V5.4 files. V5.4 stays recoverable three ways: `--strategy v54` / the "V5.4 original"
choice on the screen, the untouched planner functions inside `autocut.py`, and the original files in `recovery_V5_4/`.

## 1. What changed for the editor

| | V5.4 | V6 |
|---|---|---|
| Auto Shots choice of shots | seeded random shuffle | **measured score**, same footage + settings = same cut every time (seed not needed) |
| Auto Shots reasons | "piece of a good shot; shots are mixed in a seeded random order" | reasons built from the real numbers of each piece; every left-out shot has a reason |
| Auto Shots near-look-alikes | only exact-ish duplicates (<= 8 of 64 bits) dropped, first one wins | same rule, but a clearly better-looking duplicate replaces the first; similar shots (9-23 bits) are pushed down by the uniqueness score |
| Poor pictures | flagged shots all in, or all out (`skip`) | pushed to the back of the queue; used (and labelled) only when the length needs them; `skip` keeps V5.4's rule |
| Piece length | random 3 or 4 s | 3-4 s by motion: still footage short, moving footage longer, always inside your shot minimum/maximum |
| Longer-piece case | every shot stretched; **overran the length** when every shot had to keep 3 s (36 s for 20 s asked) | score-based choice, length respected (20 s) |
| Still shots in the longer-piece case | could run 20+ s | capped at 8 s, time goes to other shots (duration still wins if there is nothing else) |
| Story Order | plan only | **same plan, same order, same trimming**, plus a report: kept whole / shortened / left out with the reason, and warnings |
| One Block, interview, FCPXML, XDCAM, QC, delivery | - | unchanged |

Default on the screen, command line and job queue is the scored strategy. The library function `plan_edl(...)` still defaults to `v54`,
so any script that calls it behaves exactly as before.

## 2. The scoring (every factor is a measurement)

Per candidate piece, factors 0 to 1:

| factor | weight | measured from |
|---|---|---|
| quality | 0.35 | mean of exposure (brightness against your dark/blown limits, full marks 55-200) and sharpness (edge level / (blur limit x 4)); the same probe V5.4 uses |
| uniqueness | 0.30 | fingerprint distance to the closest piece already chosen (24 of 64 bits = fully different) |
| continuity | 0.15 | previous piece: same clip (stand-in for same location) and small brightness jump |
| duration | 0.20 | piece length against the length this footage deserves (motion) and the time left |
| relevance | 0.20 when active, otherwise 0 | text evidence you supply: story text matched against clip notes (see section 2b). Not active, and said so, when there is no story text or no evidence |
| repetition | -0.25 each | for every piece already chosen from the same shot |

No factor can decide alone (largest weight 0.35; 0.28 when relevance is active, because the other four are then scaled by 0.8). Unmeasurable pictures get neutral values and no reason ever claims what was not measured.
The weights are in `EditorialConfig` (editorial.py). Motion = mean frame-to-frame brightness change (ffmpeg `signalstats` YDIF, 5 fps, 160 px):
below 0.8 still, above 4 clearly moving.

Three cases, same thresholds as V5.4: SHORT (material <= 1.2 x asked: all of it, chronological; excess trimmed from the lowest-quality
footage first), SCARCE (< 2.5 x: every usable shot, longer pieces, ordered by continuity and variety instead of shuffled), PLENTY (3-4 s pieces
chosen one at a time by highest score). Protected ranges go first and whole, as before. Duplicates, `quality`, `dup_filter`, `quality_filter`,
`edge_trim`, shot min/max, the probe cap and the whole-second rule are all still honoured.

### 2b. Story relevance (optional, no AI)

Inputs, all optional: **story text** (the story's subject in words) and **clip notes** (`clipname=what is in it`, in your words). Relevance of a shot =
distinct story words found in its clip note, divided by min(story words, 3), capped at 1 (words: any language, lower case, no stop words, plural -s folded).
- Evidence is only what you typed (or per-shot text from a transcript provider, a ready hook that is **not connected to Whisper**). **File names are never evidence.**
- Shot with evidence but no match: 0.0 and the rejection says "no story terms in its clip note". Shot with no evidence: unknown, scored neutral (0.5), never penalised.
- No story text, or no evidence anywhere: relevance is off, the cut is identical to the no-story cut, and the plan says "not assessed" and why.
- It can lift lower-quality story footage into the cut (tested: a dim shot about the story beats good unrelated shots), but it never overrides the length, protected ranges, or the
  "duplicate" rule, and Story Order ignores it completely.
- Reasons: "Selected – supports the story (its clip note mentions: fire, harbour, warehouse)".
- Where to enter it: Auto Shots form (story box and clip-notes box), CLI `--story-text` / `--story-file` / `--note CLIP=TEXT`, job fields `story_text` and `clip_notes`.
  (`story` was already the story's *name* in V5.4, so it is not reused.)
- Real-video check: three clips, 18 s, story "fire at the harbour": without story 1 harbour piece; with the story and a harbour note, all 3 harbour shots, each explained; still exactly 18 s.

## 3. Story Order

`plan_story_order` is untouched. After it, `review_story_order` reads the finished plan and never changes `segments`:
- per shot: **kept whole / shortened (x s of y s) / excluded (reason)**, using V5.4's own rule as the stated reason;
- warnings: repeated similar shots, low-quality footage (too dark / blown out / blurred), abrupt visual transition (brightness jump >= 70
  between neighbouring pieces), unusually short shot (a shot under the 3 s minimum, which V5.4 leaves out, now listed; or a piece under the minimum),
  unusually long static shot (>= 8 s with motion below 0.8, only when motion could be measured).
If the review fails for any reason the plan is still made (`stats.review_failed`).

## 4. Tests

- New: `tests/test_editorial.py`, 54 tests. Whole project: 517 tests, all passing (existing modules for FCPXML, XDCAM, multicam, audio-follow, sync, QC, deliver, jobs, web included).
- Baseline: `tests/baseline_v54.json` was produced by the untouched V5.4 code on 11 scenarios. V6 reproduces it exactly for One Block, Story Order segments,
  and Auto Shots with `strategy=v54` (two seeds each).
- The ten required situations are in `tests/scenarios.py`; real ffmpeg video goes through conform, scene detection, the real probes and a real render.
- Side-by-side report for all of it: `V6_COMPARISON.md` (regenerate: `python -m tests.compare_v54_v6`).

Highlights (details in the report):
- Dark shot + blurred copy of a good shot among 8 shots, 20 s asked (real video): V5.4 used the dark shot (brightness 0); V6 rejected the blurred copy as a duplicate of the sharp original and left the dark shot out as "not needed" (quality 0.00).
- Three camera angles of one subject: V5.4 used all of them; V6 kept two and rejected the third as "excessive similarity" (9 of 64 bits), using the time for other locations.
- 12 short action shots, 20 s asked: V5.4 produced 36 s; V6 produced 20 s.
- Insufficient footage (40 s asked, 24 s of material): both give 21 s (whole-second V3 rule); V6 states it.
- Static shots: still footage never lingers beyond the cap when other footage can take the time.
- Cost: cold (nothing cached) 9 shots: V5.4 0.9 s, V6 1.4-1.7 s; about +65 ms per shot wall time with 6 parallel workers, +0.3 s CPU per shot. Cached: 0 s for both. Story Order review cold: about 1.2-1.5 s for 9 shots.
- Errors: none in any test run.

## 5. Known limitations (read before trusting it on air)

1. **Relevance is only as good as what you type.** It is word matching between your story text and your clip notes: no understanding of synonyms ("fire" does not match "firefighters"), no reading of the pictures, notes apply to the whole clip. Speech-based evidence has a hook but is not connected to the local Whisper model. No AI was added: no model, no paid API, no network. A local similarity model could be added later as an optional extra on top of this path.
2. **Continuity is limited** to same clip and brightness jump. It does not recognise locations or subjects.
3. Pictures are judged on **one second from the middle of each shot** (V3's probe). Camera shake/stability is not measured. Sharpness is a mean edge level, so flat scenes (blank wall, sky, bars) read as "blurred": inherited from V3, and now only a penalty, never a ban.
4. The 64-bit fingerprint collapses very dark or very blurred pictures to the same value (seen in tests: dark and blurred frames 0 bits apart) so they can be called duplicates of each other. A blurred copy of a sharp shot is correctly matched to it.
5. V3 quirks are kept: whole-second pieces (insufficient footage gives 21 s of 40), Story Order never goes below the shot minimum and can run over, shots under 3 s are not used.
6. Adaptive length lives inside your shot min/max (default 3-4 s). With those defaults the room is one second, plus the still-shot cap in the longer-piece case.
7. The weights (0.35/0.30/0.15/0.20) are reasoned defaults, **not tuned on your newsroom footage**. Run the comparison on real stories and adjust `EditorialConfig` if needed.
8. Motion needs the proxy and costs time on a cold cache; if it cannot be measured the length is the middle of your range and no motion claim is made.
9. The plan preview now has a warnings list and a "shot(s) not used: why" list (also in the decision-log JSON as `editorial` and `warnings`). That screen code was only syntax-checked and run through the existing web/job tests; there is no automated browser test of it.
10. Tested here on Linux with generated video and synthetic shots; not on your Mac, not on real newsroom clips.

## 6. Files

Changed: `newsedit_core/autocut.py` (strategy switch, two new plan fields; planner functions untouched), `cutaudit.py` (uses real reasons when given),
`jobs.py`, `web.py`, `__main__.py` (pass `strategy`, `story_text`, `clip_notes`; return warnings), `ui/index.html` + `ui/app.js` (Selection dropdown, warnings and not-used lists), `__init__.py` (5.5.0).
New: `newsedit_core/editorial.py`, `newsedit_core/shotmotion.py`, `tests/test_editorial.py`, `tests/scenarios.py`, `tests/make_baseline.py`,
`tests/baseline_v54.json`, `tests/compare_v54_v6.py`, `V6_COMPARISON.md`, `V6_NOTES.md`, `recovery_V5_4/` (the original V5.4 versions of the changed files).
Unchanged (identical bytes): `multicam.py`, `multicam_rules.py`, `interview.py`, `fcpxml.py`, `xdcam.py`, `render.py`, `deliver.py`, `verify.py`, `conform.py`,
`analyze.py`, `audioclip.py`, `sync.py`, `plan.py`, `shotprobe.py` and every other module.

## 7. Using it

    python -m newsedit_core autocut a.mp4 b.mp4 --mode auto --dur 50 --out edl.json                 # scored (default)
    python -m newsedit_core autocut a.mp4 b.mp4 --mode auto --dur 50 --strategy v54 --seed 1 ...    # V5.4 exactly
    python -m newsedit_core autocut a.mp4 b.mp4 --mode story_order --dur 50 ...                      # same plan as V5.4, plus warnings

`edl.json.decisions.json` holds the per-piece reasons and scores (`editorial`), every rejected shot and the Story Order `warnings`.
If the scored strategy ever fails, V5.4's planner runs instead and the note says why (`strategy_fallback`).
