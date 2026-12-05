# ClipPilot 6.5.1 - the simple screen (6.5.1 adds the progress bar)

**New front page (`/`)**: drop clips, the edit is planned by itself, press **Approve and send**.
The old screen is unchanged and lives at `/advanced` (link in its header; "Advanced screen" link in the footer of the new one).

## What an editor does now
1. Drop clips (or tap *Pick from the media folder*).
2. Look at the plan strip that appears by itself. Tap a piece to see why it is there.
3. Press **Approve and send**. The Final Cut timeline is ready to download, and opens by itself on the server Mac.

## What the program now decides
- **Edit type**: Automatic. Several clips of about the same length (60 s or more) are cut as an Interview, everything else as Auto Shots. The guess is shown in a yellow note and can be changed in *Edit type*. One Block and Story Order are chosen only by hand.
- **Style**: Package (60 s) unless Breaking or Feature is tapped.
- **Length**: filled from the style, never over 80% of the footage. Type a number to override.
- **All other settings**: from the recommended settings (same as the old "Use recommended settings" button).
- **Planning** starts about 1.5 s after the last clip is dropped and again after any change.
- **Poor pictures**: one line, "N poor shots left out. Use them anyway".
- **Interview clean-up**: one summary line, with the list of removed pauses and fillers behind "Review".
- **Camera sync failure**: a one-tap "The cameras started together: try again".

## Hidden under "More options"
Name, result (Final Cut timeline or rendered video), PCR/MCR (only where XDCAM delivery is on), pause tightening, filler words, cameras-started-together.

## Not in the simple screen (use /advanced)
Queue of several stories, per-piece Looks right / Wrong verdicts (edit memory), protected parts, story text and clip notes, manual keep/cut editing, sync review, QC watch, admin settings, jobs list.

## Not checked yet
Run on a real Mac in Chrome: the page was written and tested against the server calls (a real plan and a real timeline job pass in tests/test_v65_simple.py), but it has not been looked at in a browser by me. Check first: drop, plan, approve, and the Interview guess on a real multicam shoot.
The Interview guess uses clip lengths only, so a multicam shoot with very different lengths needs *Edit type: Interview* chosen by hand.

## 6.5.1: progress bar
Five steps at the top of the simple screen turn green one by one: Clips added, Edit planned, Approved, Cutting, Ready.
The step in progress is amber, a failed step is red, and a line under the bar says what to do next.
