# ClipPilot 6.4: edit memory (on top of 6.3)

Editors' **Looks right / Wrong** verdicts on Auto Shots plans now shape the next plan for the SAME footage.

- When a verdict is saved, ClipPilot also remembers which clip and which time range of it was judged.
- In the next Auto Shots plan (scored selection), a part of a clip marked **wrong** is pushed back (score -0.30): it is used only if the length
  cannot be filled without it, and the reason then says so. A part marked **right** gets a small favour (+0.05).
- Only the same clip, and only a part that overlaps by half or more, counts. Nothing is learned across different footage.
  If two verdicts cover a part, the newest wins. A second verdict on the same piece replaces the first.
- The verdicts are shared by the whole newsroom (any editor's verdict counts), and kept in the same database as the other feedback.
- **Repeatable:** the preview records the moment its verdicts were read (`memory_asof`); "Send exactly this plan" and "Add to queue" send it back,
  so the final cut equals the preview even if someone gave a verdict in between.
- Switch it off for one cut under Advanced: "Use what editors marked right or wrong before".
- A note in the plan says how many shots were pushed back or favoured; each affected piece's score shows `edit_memory`.
- Only Auto Shots plans are remembered (not Story Order or Interview).
- "Wrong" means "this part should not be here". If editors use Wrong for other reasons (order, length), that also pushes the footage back.

Tests: `tests/test_v63_memory.py` (editorial, storage, and end to end through the web server). Not yet tried with real editors.

See V6_3_NOTES.md for news presets, shot-size variety and interview clean-up.
