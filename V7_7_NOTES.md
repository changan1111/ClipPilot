# ClipPilot 7.7 - two panes on the real screen

## What changed
- **/advanced, Automatic cut: two boxes.** Left: the list of options for the chosen cut type (16 for Auto Shots, 20 for Interview), each with one line of help, its current value, a green *recommended* tag when it is on the recommended value, and a **Recommended** button.
  Right: the setting of the option you pick, with *What it means* and **Use recommended**. Pick another cut type and the list changes. The preset and *Use recommended settings* (the whole-form button) are in the left box.
  The inputs are the screen's own, only moved, so the rest of the screen (workflow, Preview plan, queue) is unchanged. The old *Advanced options* fold is gone: its options are in the list.
- **Protect parts.** A line that is not `clip name = IN-OUT` now shows a red warning in the list and in the setting, and Preview plan says which line is wrong ("Protect parts: the line "hello" is not in the form ...") instead of the old general message.
- The page is wider (up to 1600 px) so the two boxes use the screen. Version 7.6.0 -> **7.7.0**.

## Checked
Driven in a real browser against a running server: options listed per cut type, Recommended buttons set the real inputs, Result=render hides Original layer, bad protect text gives the warning and the named-line error, interview list shows the camera options.
## Not done
- The simple screen (/) is unchanged: it is deliberately short and has no option list.
- Not tried on a phone, and not on Windows or Mac hardware.
