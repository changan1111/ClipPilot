# ClipPilot 6.7 - panels, debates and what the pictures show

(6.6 added sound-based detection, no-wide-camera interviews, roles and anchor reaction shots. 6.7 adds the two items below.)

## Talking over each other (debate)
When two or more people with their own microphone speak at the same time for 2 s or more, the cut shows the **wide camera**
(needs a wide camera). A short interruption stays on the speaker. The plan says how many such stretches there are, and the
reason of that shot reads "wide shot: people are talking over each other". Interview mode only; off when there is no wide camera.
If the overlap covers more than 35% of the programme, the microphones are not separating the speakers (everyone leaks into every mic): the rule
stands down and the plan says so, instead of leaving the wide shot on screen most of the time.

## What the pictures show (needs scikit-image, the optional shot-size extra)
For clips suggested as, or chosen as, an Interview, 6 frames per clip are looked at with the same plain face detector as shot size:
- The camera that shows several faces together while every other camera shows one is filled in as the **Wide** camera (needs 3 or
  more clips; two clips cannot tell "wide + one close" from "two people"). A file name with *wide / ws / 2shot* still wins, and a
  role the person set is never changed.
- The note says how many people are in view, and "(a panel or debate)" from 3 people.
Without scikit-image nothing changes and nothing is claimed. No model, no download, no network.

## How the type is decided, in one place
1. Sound of the clips matches -> Interview (several cameras at one event). 2. Sound could not decide, but lengths are alike -> Interview,
labelled as a guess. 3. Otherwise Auto Shots. One Block and Story Order are chosen by hand.
Pictures then fill in the roles and the people count. They do not decide between Interview and a panel: the cutting rules are the same
(loudest own microphone, reaction shots, wide when nobody speaks or people talk over each other).

## Not done / not checked
- **Press conference.** Cameras at a lectern usually share one sound feed, so no camera's microphone says who is on screen. The existing
  safety rule then cuts a rotation (6 s on each close camera, 4 s wide) and says so. A single-camera press conference is not an
  Interview (needs 2 or more cameras).
- The face detector only finds faces looking roughly at the camera. Tested on one photograph and synthetic frames, not on real footage.
- The overlap rule and the "talking over" threshold (8 dB, 2 s) are starting values to tune on real debates.

## 6.7.1: the screen always says which edit type it chose
Under Edit type, four buttons (Auto Shots, Interview, One Block, Story Order) show the type in use, and one line says who chose it and why:
"ClipPilot chose Auto Shots: several different shots ..." or "ClipPilot chose Interview: the sound of these clips matches ...".
Tap another button if it is wrong. "Let ClipPilot decide" goes back to automatic. Before this, only an Interview choice was explained.
