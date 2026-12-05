# ClipPilot 7.3 - learning which shots editors replace, and why

Built on 7.2. Before this, learning compared a ClipPilot cut and the editor's final only by numbers. It could not say WHICH shots were swapped.

## What was added
- **replace.py (new).** Lines ClipPilot's cut up with the editor's final shot by shot (picture fingerprint + brightness).
  Each ClipPilot shot is: kept, retimed, moved, replaced (gone, another shot in its place), or removed (gone, nothing in its place). Shots only in the final are "inserted".
- **For every replacement:** the dropped shot and its replacement (size, movement, sharpness, brightness, faces, how much it looks like the rest of the cut),
  the context (opener / body / closer, neighbours' sizes and faces, story type, editor) and the likely WHY.
- **The WHY is inferred from measured differences, not told by the editor.** Codes: same_size_in_a_row, still_for_movement, movement_for_calm, sharper,
  better_exposure, less_repetitive, person_added, person_removed, shorter_piece, longer_piece, same_scene_other_moment, no_measured_reason.
- **Habits.** For each trait the share of REPLACED shots that have it is set against the share of KEPT shots. A habit needs >= 15 points more, >= 1.5 times as often,
  >= 30 replacements, >= 10 stories. Pairs where < 30% of ClipPilot's shots are found again in the final are stored but not counted.
- **Commands.** `learn replacements FOLDER [--clippilot-dir DIR]` writes REPLACEMENTS.md and _learning/replacements.json. `learn feedback` now also runs it.
- **Plan sidecar (optional).** `replace.write_plan_sidecar(plan, "<cut name>.plan.json")` next to a ClipPilot cut lets the report show how often editors replace shots by ClipPilot's own reason.
- **Applied to cuts, bounded.** Only two numbers can change, from _learning/applied.json "editorial": size_repeat_penalty (0.12 to 0.24) and the new
  static_penalty (0 to 0.15, off by default) for still pictures. Only when learning_apply is true. A still shot is never banned, only pushed back; the log shows the penalty.
  New: editorial.config_with(), plan_edl(learned_ec=...), web.App.learned_ec(), job payload "learned_ec" (frozen into the job like edit memory).
- learn.detect_shots() split out of read_video (same behaviour).

## Tests
Full suite passes on Linux (40 modules). New: tests/test_replace.py (31 tests, including real generated video files).

## NOT CHECKED - read this
- Real newsroom footage. A re-grade, graphic overlay, dissolve or reframe can make unchanged shots fail to match.
- Face / shot-size detection (end-to-end tests ran with faces off).
- Nothing yet writes the plan sidecar when a cut is delivered, so "ClipPilot's own reason" stays empty until that is wired.
- Speed on thousands of pairs, any run on Windows.
