# ClipPilot 7.5 - new name, new look, two-box settings screen

## What changed
- **Renamed the product (old name: Kairos) to ClipPilot** on every screen, launcher, message and document that people read. The Python package name `newsedit_core` is unchanged. The learning folder is now `feedback/clippilot` (was `feedback/kairos`), the option is `--clippilot-dir`, and the saved learning records use `clippilot` instead of `kairos`; nothing was deployed, so there is no old data to carry over.
  The stop script is now `STOP_CLIPPILOT.bat`. The default Windows output folder for new installs is `ClipPilot` (existing settings files keep their own paths).
- **New logo** (`ui/logo.png`, a real PNG file, not base64). Its watermark corner is cropped off and its edges fade out, so it sits on the page background.
- **Dark, colourful theme** taken from the logo's own background, on the simple screen, the advanced screen and the settings screen.
- **New Settings screen** at `/settings` (also `ClipPilot_Settings_HTML/settings.html`, works offline). It replaces the four separate settings pages.
  Full page, two boxes. Left: the list of options for the chosen edit type (Auto Shots, Interview, One Block, Story Order), each with one line of help,
  its current value and a **Recommended** button, plus **Use all recommended**. Right: the setting for the option you tapped, with what it means, an example, the
  recommended value and the command line / job JSON, rebuilt as you change anything. Links added in both footers/headers.
- Version 7.4.0 -> **7.5.0**.

## Checked
Settings page driven in a real browser under the server's security policy (no console errors; options, Recommended buttons, edit-type switch, outputs).
test_web, test_v65_simple, test_v71_folders, test_v62_ui_and_layer, test_v63_presets pass. The .bat files were LF in the zip; they are now CRLF as Windows expects.

## NOT done
- The two install PDFs still say 7.4 and the old name; they are not regenerated.
- Older V*_NOTES.md files keep the old name (history).
- The full test suite was not run end to end (it takes several minutes here); only the UI/web tests above.

## Added last: preview, send, and both layers
- Settings screen: **Preview plan**, **Preview edited copy** and **Send to timeline** buttons, plus two new options, **Result** (timeline or rendered video) and **Original layer** (on is recommended).
- **Preview edited copy** draws the EDITED layer and the ORIGINAL layer under it, with a slider that shows the same moment in both. Inside ClipPilot it shows your real plan; opened on its own it shows a clearly marked SAMPLE layout.
- **Send to timeline** (inside ClipPilot) makes the timeline, then opens the finished .fcpxml and counts the edited pieces and the ORIG_ clips under them, and says so if the original layer is missing.
- The timeline made through the API now keeps the original layer unless the caller sends `ref_layer: false` (before, leaving it out meant no original layer).
- `python3 -m newsedit_core fcpxml edl.json out.fcpxml --original-layer` gives the same two-layer timeline from the command line.
- Tests: tests/test_v75_layers.py builds real timelines through the server from real clips and checks every piece has its muted original under it.

## Changing the product name later (one place)
Edit `"name"` in `brand.json`, run `python3 APPLY_BRAND.py` (use `--dry-run` first), replace `newsedit_core/ui/logo.png`, then rename the project folder.
The script changes the name in every text file, launcher, test and screen, in all three spellings (ClipPilot, CLIPPILOT, clippilot), renames files and folders that contain it
(`STOP_<NAME>.bat`, `<Name>_Settings_HTML`, the PDF names) and the learning folder becomes `feedback/<name in lower case>`. It leaves the version notes and your `newsedit*.json` settings alone.
A trial rename to another name passed the learning, replacement, folder, Windows and layer tests.
