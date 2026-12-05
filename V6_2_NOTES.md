# ClipPilot 6.2: simpler screen, workflow tracker, original layer under every piece

## What the editor sees now
1. **Pick a cut type** (the four tiles at the top of "Automatic cut").
2. **Use recommended settings** (one button). It ticks every clip if none is ticked and sets: scored selection, skip bad pictures when there is
   enough good footage, no buffer, no story text / notes / protected parts, Final Cut timeline as the result, original layer ON.
   Interview also gets: loudest-mic follow, wide shot every 20 s for 4 s, speech timing on.
3. Type the **length**. Then **Preview plan**, then **Add to queue**, then **Send all**.
Everything else is inside **Advanced options** (closed). Manual keep/cut editing is inside a closed "Manual edit" box.

## Workflow tracker (top of the page, always visible)
Nine stages, each turns green when done, and "NEXT:" says the one thing to do:
1 Clips chosen, 2 Cut type picked, 3 Recommended settings, 4 Length set, 5 Plan previewed, 6 Pieces checked (optional),
7 Added to queue, 8 Sent, 9 Finished (the job is done; a failed job turns stage 9 red).
Changing the form after a preview voids stage 5. "Start a new story" clears the tracker.
"Add to queue" needs a current preview, and the queue keeps the previewed plan's seed.

## Original layer (Final Cut Pro timeline)
Every edited piece now carries its own untouched original: same file, same source moment, same length, muted, on a lane below the picture
(`ORIG_01_name`, `ORIG_02_name`, ...). It is connected to its piece, so it moves with it. Switch the top clip off to compare edited and original.
(V6.1 added only the first clip and only under the first piece.) Pieces are not given extra handles, so neighbouring originals never overlap.
The "Result" menu chooses Final Cut timeline (default) or a rendered video for playout.

## Changed files
`newsedit_core/fcpxml.py` (original layer), `ui/index.html`, `ui/app.js`, `ui/style.css`; tests: `test_v3gaps.py` updated, `test_v62_ui_and_layer.py` new.
Not tested in Final Cut Pro itself (no Mac here): please open one timeline and check the lanes.
