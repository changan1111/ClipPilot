# ClipPilot 7.4 + statement check (printout to verify a bite)

## What was added
`python -m newsedit_core brief CLIP.mp4 --range 324s-370.5s [--out check.txt]`
Prints the words said in a range of a clip, sentence by sentence, with times. Words the speech model was unsure of (under 0.5) are marked with a ?.
It also says whether the range starts at the beginning of a sentence and ends where a sentence ends, shows the model's certainty
(high / medium / low) and lists what the person must listen for (first and last sentence, names, numbers, places). `--out` saves the same page as a text file for printing.
The plain `brief CLIP.mp4` run now ends with the exact command to print its proposed range.
Time formats for --range: 324s, 324.5, 5:24, 1:05:24 (a bare IN-OUT of seconds also works here; the Key statement box on the screen still needs 324s-370.5s).

## Files
newsedit_core/brief.py (parse_range, check_range, render_check, CLI), tests/test_brief_check.py (8 tests with a fake speech model).

## NOT checked
The real speech model on real Tamil audio. The printout shows what the model heard, so it can be wrong in exactly the places it is unsure of;
a person must still listen. It is not shown on the web screen yet, and nothing here is subtitles.
