# V5.4 vs V6: Auto Shots and Story Order, identical footage and settings

## Part 1 - the ten situations of the brief (synthetic shots with known measurements)

### 01 multiple angles of one subject  (asked 20 s, quality=use)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | SHOTS | SHOTS (PLENTY) |
| output length | 20 s | 20 s |
| pieces | 6 | 5 |
| sequence | cam_c 12.2-15.2, cam_b 12.2-15.2, cam_c 0.2-3.2, cam_a 0.2-3.2, cam_a 12.2-15.2, cam_b 0.2-5.2 | cam_a 0.2-4.2, cam_a 12.2-16.2, cam_b 12.2-16.2, cam_c 12.2-16.2, cam_c 0.2-4.2 |
| planner time | 1.0 ms | 1.1 ms |
| errors | none | none |
| left out | - | cam_b 0.0-12.0: Rejected – excessive similarity to selected footage (closest chosen piece, cam_a 0.2 s, differs by 9 of 64 fingerprint bits) |

V6 selected pieces and their reasons:
- cam_a 0.2-4.2 s (score 0.956): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- cam_a 12.2-16.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 32 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- cam_b 12.2-16.2 s (score 0.919): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 35 of 64 fingerprint bits); Selected – continues from the previous piece (similar brightness)
- cam_c 12.2-16.2 s (score 0.919): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 30 of 64 fingerprint bits); Selected – continues from the previous piece (similar brightness)
- cam_c 0.2-4.2 s (score 0.754): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – visually different from the previous piece (32 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)

Story Order (plan identical to V5.4: yes; review 0.4 ms): 6 pieces, 20 s; 6 shortened, 0 excluded
- cam_a 0.0-12.0: Shortened – 3.0 s kept of 12.0 s (existing proportional trim to fill the length)
- cam_a 12.0-22.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- cam_b 0.0-12.0: Shortened – 3.0 s kept of 12.0 s (existing proportional trim to fill the length)
- cam_b 12.0-22.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- cam_c 0.0-12.0: Shortened – 3.0 s kept of 12.0 s (existing proportional trim to fill the length)
- cam_c 12.0-22.0: Shortened – 5.0 s kept of 10.0 s (existing proportional trim to fill the length)

### 02 near-duplicate shots  (asked 14 s, quality=use)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | LONG | LONG (SCARCE) |
| output length | 14 s | 14 s |
| pieces | 4 | 4 |
| sequence | a 40.2-43.2, a 0.2-4.2, a 32.2-35.2, a 16.2-20.2 | a 0.2-4.2, a 16.2-20.2, a 32.2-35.2, a 40.2-43.2 |
| planner time | 0.3 ms | 1.2 ms |
| errors | none | none |
| left out | a 8.0-16.0: looks like an earlier shot<br>a 24.0-32.0: looks like an earlier shot | a 8.0-16.0: Rejected – duplicate footage (looks like a 0.0-8.0 s, 3 of 64 fingerprint bits apart)<br>a 24.0-32.0: Rejected – duplicate footage (looks like a 16.0-24.0 s, 5 of 64 fingerprint bits apart) |

V6 selected pieces and their reasons:
- a 0.2-4.2 s (score 0.956): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- a 16.2-20.2 s (score 0.941): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 32.2-35.2 s (score 0.891): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 37 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 40.2-43.2 s (score 0.891): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 29 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)

Story Order (plan identical to V5.4: yes; review 0.3 ms): 5 pieces, 15 s; 5 shortened, 1 excluded
- a 0.0-8.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 8.0-16.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 16.0-24.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 24.0-32.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 32.0-40.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 40.0-48.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- Warning – repeated similar shots: looks like a 0.2 s at 0.0 s in the programme (3 of 64 fingerprint bits apart). Both kept, order unchanged.
- Warning – repeated similar shots: looks like a 16.2 s at 6.0 s in the programme (5 of 64 fingerprint bits apart). Both kept, order unchanged.

### 03 blurred and poorly exposed (quality use)  (asked 20 s, quality=use)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | SHOTS | SHOTS (PLENTY) |
| output length | 20 s | 20 s |
| pieces | 5 | 5 |
| sequence | a 16.2-20.2, a 24.2-28.2, a 48.2-52.2, a 0.2-3.2, a 56.2-61.2 | a 0.2-4.2, a 32.2-36.2, a 48.2-52.2, a 56.2-60.2, a 40.2-44.2 |
| planner time | 0.4 ms | 0.8 ms |
| errors | none | none |
| left out | - | a 8.0-16.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.33, uniqueness 1.00)<br>a 16.0-24.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.54, uniqueness 1.00)<br>a 24.0-32.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.38, uniqueness 1.00) |

V6 selected pieces and their reasons:
- a 0.2-4.2 s (score 0.956): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- a 32.2-36.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 48.2-52.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 27 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 56.2-60.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 40.2-44.2 s (score 0.929): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 23 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)

Story Order (plan identical to V5.4: yes; review 0.3 ms): 7 pieces, 21 s; 7 shortened, 1 excluded
- a 0.0-8.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 8.0-16.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 16.0-24.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 24.0-32.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 32.0-40.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 40.0-48.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 48.0-56.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 56.0-64.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- Warning – low-quality footage: too dark (brightness 12). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 120 to 12 between 0.0 s and 3.0 s in the programme.
- Warning – low-quality footage: blurred (sharpness 1.0). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 12 to 120 between 3.0 s and 6.0 s in the programme.
- Warning – low-quality footage: blown out (brightness 250). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 120 to 250 between 6.0 s and 9.0 s in the programme.
- Warning – abrupt visual transition: brightness jumps from 250 to 120 between 9.0 s and 12.0 s in the programme.

### 03b blurred and poorly exposed (quality skip)  (asked 20 s, quality=skip)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | LONG | LONG (SCARCE) |
| output length | 20 s | 20 s |
| pieces | 5 | 5 |
| sequence | a 40.2-44.2, a 48.2-52.2, a 56.2-60.2, a 0.2-4.2, a 32.2-36.2 | a 0.2-4.2, a 32.2-36.2, a 48.2-52.2, a 56.2-60.2, a 40.2-44.2 |
| planner time | 0.4 ms | 0.7 ms |
| errors | none | none |
| left out | a 8.0-16.0: flagged by the picture check (dark, blown out or blurred); there was enough good material without it<br>a 16.0-24.0: flagged by the picture check (dark, blown out or blurred); there was enough good material without it<br>a 24.0-32.0: flagged by the picture check (dark, blown out or blurred); there was enough good material without it | a 8.0-16.0: Rejected – poor picture quality (too dark (brightness 12)); there was enough good footage without it<br>a 16.0-24.0: Rejected – poor picture quality (blurred (sharpness 1.0)); there was enough good footage without it<br>a 24.0-32.0: Rejected – poor picture quality (blown out (brightness 250)); there was enough good footage without it |

V6 selected pieces and their reasons:
- a 0.2-4.2 s (score 0.956): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- a 32.2-36.2 s (score 0.941): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 48.2-52.2 s (score 0.941): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 27 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 56.2-60.2 s (score 0.941): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 40.2-44.2 s (score 0.929): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 23 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)

Story Order (plan identical to V5.4: yes; review 0.4 ms): 7 pieces, 21 s; 7 shortened, 1 excluded
- a 0.0-8.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 8.0-16.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 16.0-24.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 24.0-32.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 32.0-40.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 40.0-48.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 48.0-56.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 56.0-64.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- Warning – low-quality footage: too dark (brightness 12). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 120 to 12 between 0.0 s and 3.0 s in the programme.
- Warning – low-quality footage: blurred (sharpness 1.0). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 12 to 120 between 3.0 s and 6.0 s in the programme.
- Warning – low-quality footage: blown out (brightness 250). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 120 to 250 between 6.0 s and 9.0 s in the programme.
- Warning – abrupt visual transition: brightness jumps from 250 to 120 between 9.0 s and 12.0 s in the programme.

### 04 several locations  (asked 24 s, quality=use)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | SHOTS | SHOTS (PLENTY) |
| output length | 24 s | 24 s |
| pieces | 7 | 6 |
| sequence | harbour 10.2-13.2, street 0.2-4.2, street 10.2-14.2, office 10.2-13.2, market 0.2-4.2, harbour 0.2-3.2, office 0.2-3.2 | harbour 0.2-4.2, harbour 10.2-14.2, office 10.2-14.2, office 0.2-4.2, market 10.2-14.2, market 0.2-4.2 |
| planner time | 0.3 ms | 1.4 ms |
| errors | none | none |
| left out | - | street 0.0-10.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>street 10.0-20.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00) |

V6 selected pieces and their reasons:
- harbour 0.2-4.2 s (score 0.956): Selected – high picture quality (quality 0.88: brightness 150, sharpness 9.0)
- harbour 10.2-14.2 s (score 0.936): Selected – high picture quality (quality 0.88: brightness 155, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 37 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- office 10.2-14.2 s (score 0.876): Selected – high picture quality (quality 0.88: brightness 115, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits)
- office 0.2-4.2 s (score 0.936): Selected – high picture quality (quality 0.88: brightness 110, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 25 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- market 10.2-14.2 s (score 0.903): Selected – high picture quality (quality 0.88: brightness 95, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 35 of 64 fingerprint bits)
- market 0.2-4.2 s (score 0.936): Selected – high picture quality (quality 0.88: brightness 90, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 32 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)

Story Order (plan identical to V5.4: yes; review 0.3 ms): 8 pieces, 24 s; 8 shortened, 0 excluded
- harbour 0.0-10.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- harbour 10.0-20.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- market 0.0-10.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- market 10.0-20.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- office 0.0-10.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- office 10.0-20.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- street 0.0-10.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- street 10.0-20.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)

### 05 long static shots  (asked 20 s, quality=use)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | SHOTS | SHOTS (PLENTY) |
| output length | 20 s | 20 s |
| pieces | 6 | 6 |
| sequence | a 30.2-33.2, a 60.2-64.2, a 69.2-72.2, a 0.2-3.2, a 33.2-36.2, a 64.2-68.2 | a 0.2-3.2, a 30.2-33.2, a 60.2-64.2, a 69.2-73.2, a 3.2-6.2, a 33.2-36.2 |
| planner time | 0.3 ms | 0.7 ms |
| errors | none | none |
| left out | - |  |

V6 selected pieces and their reasons:
- a 0.2-3.2 s (score 0.956): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – still footage kept short (3 s)
- a 30.2-33.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 33 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness); Selected – still footage kept short (3 s)
- a 60.2-64.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 32 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness); Selected – moving footage given the longer length (4 s)
- a 69.2-73.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness); Selected – moving footage given the longer length (4 s)
- a 3.2-6.2 s (score 0.391): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – visually different from the previous piece (28 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness); Selected – still footage kept short (3 s); Selected – needed to maintain duration: no better unused footage was left (a second piece from a shot already used; similar to earlier footage, 0 of 64 bits apart)
- a 33.2-36.2 s (score 0.391): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – visually different from the previous piece (33 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness); Selected – still footage kept short (3 s); Selected – needed to maintain duration: no better unused footage was left (a second piece from a shot already used; similar to earlier footage, 0 of 64 bits apart)

Story Order (plan identical to V5.4: yes; review 0.2 ms): 4 pieces, 20 s; 4 shortened, 0 excluded
- a 0.0-30.0: Shortened – 7.0 s kept of 30.0 s (existing proportional trim to fill the length)
- a 30.0-60.0: Shortened – 7.0 s kept of 30.0 s (existing proportional trim to fill the length)
- a 60.0-69.0: Shortened – 3.0 s kept of 9.0 s (existing proportional trim to fill the length)
- a 69.0-78.0: Shortened – 3.0 s kept of 9.0 s (existing proportional trim to fill the length)

### 06 short action shots  (asked 20 s, quality=use)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | LONG | SHOTS (PLENTY) |
| output length | 36 s | 20 s |
| pieces | 12 | 6 |
| sequence | a 28.2-31.2, a 44.2-47.2, a 0.2-3.2, a 32.2-35.2, a 20.2-23.2, a 24.2-27.2, a 12.2-15.2, a 40.2-43.2, a 16.2-19.2, a 4.2-7.2, a 36.2-39.2, a 8.2-11.2 | a 0.2-3.2, a 4.2-7.2, a 8.2-11.2, a 12.2-15.2, a 16.2-19.2, a 20.2-25.2 |
| planner time | 0.7 ms | 1.1 ms |
| errors | none | none |
| left out | - | a 24.0-28.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>a 28.0-32.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>a 32.0-36.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>a 36.0-40.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>a 40.0-44.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>a 44.0-48.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00) |

V6 selected pieces and their reasons:
- a 0.2-3.2 s (score 0.906): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- a 4.2-7.2 s (score 0.891): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 38 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 8.2-11.2 s (score 0.891): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 30 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 12.2-15.2 s (score 0.891): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 16.2-19.2 s (score 0.891): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 32 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 20.2-25.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)  [extended 2 s past the shot's end to meet the duration (as in V5.4)]

Story Order (plan identical to V5.4: yes; review 0.4 ms): 7 pieces, 21 s; 7 shortened, 5 excluded
- a 0.0-4.0: Shortened – 3.0 s kept of 4.0 s (existing proportional trim to fill the length)
- a 4.0-8.0: Shortened – 3.0 s kept of 4.0 s (existing proportional trim to fill the length)
- a 8.0-12.0: Shortened – 3.0 s kept of 4.0 s (existing proportional trim to fill the length)
- a 12.0-16.0: Shortened – 3.0 s kept of 4.0 s (existing proportional trim to fill the length)
- a 16.0-20.0: Shortened – 3.0 s kept of 4.0 s (existing proportional trim to fill the length)
- a 20.0-24.0: Shortened – 3.0 s kept of 4.0 s (existing proportional trim to fill the length)
- a 24.0-28.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 28.0-32.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 32.0-36.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 36.0-40.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 40.0-44.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 44.0-48.0: Shortened – 3.0 s kept of 4.0 s (existing proportional trim to fill the length)

### 07 important footage, lower quality (protected)  (asked 20 s, quality=skip, protected part)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | SHOTS | SHOTS (PLENTY) |
| output length | 20 s | 20 s |
| pieces | 4 | 4 |
| sequence | a 8.0-16.0, a 40.2-43.2, a 16.2-20.2, a 24.2-29.2 | a 8.0-16.0, a 0.2-4.2, a 16.2-20.2, a 32.2-36.2 |
| planner time | 0.3 ms | 0.7 ms |
| errors | none | none |
| left out | a 8.0-16.0: flagged by the picture check (dark, blown out or blurred); there was enough good material without it | a 8.0-16.0: Rejected – poor picture quality (too dark (brightness 14)); there was enough good footage without it<br>a 24.0-32.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 0.96)<br>a 40.0-48.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>a 48.0-56.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00) |

V6 selected pieces and their reasons:
- a 8.0-16.0 s (score -): Selected – protected: you asked to keep this part whole
- a 0.2-4.2 s (score 0.956): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- a 16.2-20.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 38 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 32.2-36.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 30 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)

Story Order (plan identical to V5.4: yes; review 0.3 ms): 5 pieces, 20 s; 4 shortened, 2 excluded
- a 0.0-8.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 16.0-24.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 24.0-32.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 32.0-40.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- a 40.0-48.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- a 48.0-56.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- Warning – low-quality footage: too dark (brightness 14). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 120 to 14 between 0.0 s and 3.0 s in the programme.

### 08 insufficient footage  (asked 40 s, quality=use)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | FULL | FULL (SHORT) |
| output length | 21 s | 21 s |
| pieces | 3 | 3 |
| sequence | a 0.2-7.2, a 8.2-15.2, a 16.2-23.2 | a 0.2-7.2, a 8.2-15.2, a 16.2-23.2 |
| planner time | 0.2 ms | 0.5 ms |
| errors | none | none |
| left out | - |  |

V6 selected pieces and their reasons:
- a 0.2-7.2 s (score 0.956): Selected – needed to maintain duration: little footage, all usable footage is used; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- a 8.2-15.2 s (score 0.941): Selected – needed to maintain duration: little footage, all usable footage is used; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 34 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 16.2-23.2 s (score 0.941): Selected – needed to maintain duration: little footage, all usable footage is used; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 32 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)

Story Order (plan identical to V5.4: yes; review 0.2 ms): 2 pieces, 24 s; 0 shortened, 0 excluded

### 09 excess footage  (asked 15 s, quality=use)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | SHOTS | SHOTS (PLENTY) |
| output length | 15 s | 15 s |
| pieces | 4 | 4 |
| sequence | a 0.2-3.2, a 14.2-18.2, b 56.2-60.2, b 14.2-18.2 | a 0.2-4.2, a 14.2-18.2, a 28.2-32.2, a 56.2-59.2 |
| planner time | 0.6 ms | 1.1 ms |
| errors | none | none |
| left out | - | a 42.0-56.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 0.88)<br>a 70.0-84.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>b 0.0-14.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>b 14.0-28.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>b 28.0-42.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>b 42.0-56.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00)<br>b 56.0-70.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 0.96)<br>b 70.0-84.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.88, uniqueness 1.00) |

V6 selected pieces and their reasons:
- a 0.2-4.2 s (score 0.956): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- a 14.2-18.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 26 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 28.2-32.2 s (score 0.941): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 30 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- a 56.2-59.2 s (score 0.891): Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)

Story Order (plan identical to V5.4: yes; review 0.3 ms): 5 pieces, 15 s; 5 shortened, 7 excluded
- a 0.0-14.0: Shortened – 3.0 s kept of 14.0 s (existing proportional trim to fill the length)
- a 14.0-28.0: Shortened – 3.0 s kept of 14.0 s (existing proportional trim to fill the length)
- a 28.0-42.0: Shortened – 3.0 s kept of 14.0 s (existing proportional trim to fill the length)
- a 42.0-56.0: Shortened – 3.0 s kept of 14.0 s (existing proportional trim to fill the length)
- a 56.0-70.0: Shortened – 3.0 s kept of 14.0 s (existing proportional trim to fill the length)
- a 70.0-84.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- b 0.0-14.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- b 14.0-28.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- b 28.0-42.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- b 42.0-56.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- b 56.0-70.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)
- b 70.0-84.0: Excluded – no room left in the length asked (existing proportional rule; order unchanged)

### 10 mixed chronological  (asked 30 s, quality=use, protected part)
| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |
|---|---|---|
| mode / case | LONG | LONG (SCARCE) |
| output length | 30 s | 30 s |
| pieces | 6 | 6 |
| sequence | a 10.0-16.0, a 30.2-33.2, b 0.2-5.2, b 24.2-28.2, a 0.2-5.2, a 16.2-23.2 | a 10.0-16.0, a 0.2-5.2, a 30.2-33.2, b 0.2-5.2, b 24.2-28.2, a 16.2-23.2 |
| planner time | 0.3 ms | 0.7 ms |
| errors | none | none |
| left out | b 12.0-24.0: looks like an earlier shot | b 12.0-24.0: Rejected – duplicate footage (looks like a 0.0-10.0 s, 4 of 64 fingerprint bits apart)<br>a 10.0-16.0: Rejected – already covered by a protected range (kept whole at the front) |

V6 selected pieces and their reasons:
- a 10.0-16.0 s (score -): Selected – protected: you asked to keep this part whole
- a 0.2-5.2 s (score 0.956): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0)
- a 30.2-33.2 s (score 0.891): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 37 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- b 0.2-5.2 s (score 0.919): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.88: brightness 120, sharpness 9.0); Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – continues from the previous piece (similar brightness)
- b 24.2-28.2 s (score 0.691): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length (picture flagged blown out (brightness 240)); Selected – unique footage (the closest earlier piece differs by 27 of 64 fingerprint bits)
- a 16.2-23.2 s (score 0.669): Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length (picture flagged too dark (brightness 20)); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits)

Story Order (plan identical to V5.4: yes; review 0.4 ms): 7 pieces, 30 s; 6 shortened, 0 excluded
- a 0.0-10.0: Shortened – 3.0 s kept of 10.0 s (existing proportional trim to fill the length)
- a 16.0-30.0: Shortened – 5.0 s kept of 14.0 s (existing proportional trim to fill the length)
- a 30.0-39.0: Shortened – 3.0 s kept of 9.0 s (existing proportional trim to fill the length)
- b 0.0-12.0: Shortened – 4.0 s kept of 12.0 s (existing proportional trim to fill the length)
- b 12.0-24.0: Shortened – 4.0 s kept of 12.0 s (existing proportional trim to fill the length)
- b 24.0-34.0: Shortened – 5.0 s kept of 10.0 s (existing proportional trim to fill the length)
- Warning – low-quality footage: too dark (brightness 20). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 20 to 120 between 9.0 s and 14.0 s in the programme.
- Warning – repeated similar shots: looks like a 0.2 s at 0.0 s in the programme (4 of 64 fingerprint bits apart). Both kept, order unchanged.
- Warning – low-quality footage: blown out (brightness 240). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 120 to 240 between 21.0 s and 25.0 s in the programme.

### Summary of part 1

| scenario | asked | V5.4 length | V6 length | V5.4 pieces | V6 pieces | errors |
|---|---|---|---|---|---|---|
| 01 multiple angles of one subject | 20 | 20 | 20 | 6 | 5 | none |
| 02 near-duplicate shots | 14 | 14 | 14 | 4 | 4 | none |
| 03 blurred and poorly exposed (quality use) | 20 | 20 | 20 | 5 | 5 | none |
| 03b blurred and poorly exposed (quality skip) | 20 | 20 | 20 | 5 | 5 | none |
| 04 several locations | 24 | 24 | 24 | 7 | 6 | none |
| 05 long static shots | 20 | 20 | 20 | 6 | 6 | none |
| 06 short action shots | 20 | 36 | 20 | 12 | 6 | none |
| 07 important footage, lower quality (protected) | 20 | 20 | 20 | 4 | 4 | none |
| 08 insufficient footage | 40 | 21 | 21 | 3 | 3 | none |
| 09 excess footage | 15 | 15 | 15 | 4 | 4 | none |
| 10 mixed chronological | 30 | 30 | 30 | 6 | 6 | none |

## Part 2 - real video through the real pipeline

Footage (generated with ffmpeg, 320x180, 25 fps, a hard cut every 8 s):
- **story_a.mp4**: moving test pattern | still (frozen mandelbrot frame) | the moving pattern, far too dark | the moving pattern, heavily blurred | moving cellular pattern
- **story_b.mp4**: the SAME moving test pattern as story_a shot 1 | moving fractal | still (frozen life frame) | moving cellular automaton

Conform + scene analysis of both clips: 9.9 s (shared by both versions).

### Auto Shots, 20 s asked, quality=use
**V5.4 (seed 1)**: 
- SHOTS; 5 pieces, 20 s planned, rendered file 20.00 s; planning time cold 0.91 s, with cached probes 0.00 s
- sequence: story_a 8.2-12.2, story_b 16.2-20.2, story_b 24.2-28.2, story_a 16.2-20.2, story_a 32.2-36.2
- left out story_a 24.0-32.0: looks like an earlier shot
- left out story_b 0.0-8.0: looks like an earlier shot

**V6 scored**: 
- SHOTS; 5 pieces, 20 s planned, rendered file 20.00 s; planning time cold 1.55 s, with cached probes 0.00 s
- sequence: story_a 32.2-37.2, story_b 16.2-19.2, story_b 24.2-28.2, story_b 8.2-12.2, story_a 0.2-4.2
- left out story_a 24.0-32.0: Rejected – duplicate footage (looks like story_a 0.0-8.0 s, 1 of 64 fingerprint bits apart)
- left out story_b 0.0-8.0: Rejected – duplicate footage (looks like story_a 0.0-8.0 s, 0 of 64 fingerprint bits apart)
- left out story_a 8.0-16.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.65, uniqueness 0.88)
- left out story_a 16.0-24.0: Rejected – not needed: the requested duration was filled by footage with better combined scores (this shot: quality 0.00, uniqueness 0.75)
- piece story_a 32.2-37.2: Selected – high picture quality (quality 1.00: brightness 114, sharpness 20.5)
- piece story_b 16.2-19.2: Selected – high picture quality (quality 1.00: brightness 100, sharpness 44.3); Selected – unique footage (the closest earlier piece differs by 32 of 64 fingerprint bits); Selected – still footage kept short (3 s)
- piece story_b 24.2-28.2: Selected – high picture quality (quality 1.00: brightness 141, sharpness 78.3); Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – moving footage given the longer length (4 s)
- piece story_b 8.2-12.2: Selected – high picture quality (quality 0.74: brightness 131, sharpness 5.8); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness); Selected – moving footage given the longer length (4 s)
- piece story_a 0.2-4.2: Selected – unique footage (the closest earlier piece differs by 29 of 64 fingerprint bits); Selected – moving footage given the longer length (4 s)

### Auto Shots, 20 s asked, quality=skip
**V5.4 (seed 1)**: 
- LONG; 6 pieces, 20 s planned, rendered file 20.00 s; planning time cold 0.87 s, with cached probes 0.00 s
- sequence: story_a 32.2-35.2, story_b 8.2-11.2, story_b 24.2-27.2, story_a 0.2-4.2, story_b 16.2-19.2, story_a 8.2-12.2
- left out story_a 16.0-24.0: flagged by the picture check (dark, blown out or blurred); there was enough good material without it
- left out story_a 24.0-32.0: looks like an earlier shot
- left out story_b 0.0-8.0: looks like an earlier shot

**V6 scored**: 
- LONG; 6 pieces, 20 s planned, rendered file 20.00 s; planning time cold 1.60 s, with cached probes 0.00 s
- sequence: story_a 32.2-35.2, story_a 0.2-4.2, story_b 8.2-11.2, story_b 24.2-27.2, story_a 8.2-12.2, story_b 16.2-19.2
- left out story_a 24.0-32.0: Rejected – duplicate footage (looks like story_a 0.0-8.0 s, 1 of 64 fingerprint bits apart)
- left out story_b 0.0-8.0: Rejected – duplicate footage (looks like story_a 0.0-8.0 s, 0 of 64 fingerprint bits apart)
- left out story_a 16.0-24.0: Rejected – poor picture quality (too dark (brightness 0)); there was enough good footage without it
- piece story_a 32.2-35.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 1.00: brightness 114, sharpness 20.5)
- piece story_a 0.2-4.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness); Selected – moving footage given the longer length (4 s)
- piece story_b 8.2-11.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.74: brightness 131, sharpness 5.8); Selected – unique footage (the closest earlier piece differs by 30 of 64 fingerprint bits)
- piece story_b 24.2-27.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 1.00: brightness 141, sharpness 78.3); Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- piece story_a 8.2-12.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – unique footage (the closest earlier piece differs by 21 of 64 fingerprint bits)
- piece story_b 16.2-19.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 1.00: brightness 100, sharpness 44.3); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits); Selected – still footage kept short (3 s)

### Auto Shots, 40 s asked, quality=use
**V5.4 (seed 1)**: 
- LONG; 7 pieces, 40 s planned, rendered file 40.00 s; planning time cold 0.80 s, with cached probes 0.00 s
- sequence: story_a 32.2-38.2, story_b 24.2-29.2, story_b 16.2-21.2, story_a 16.2-22.2, story_a 0.2-6.2, story_b 8.2-14.2, story_a 8.2-14.2
- left out story_a 24.0-32.0: looks like an earlier shot
- left out story_b 0.0-8.0: looks like an earlier shot

**V6 scored**: 
- LONG; 7 pieces, 40 s planned, rendered file 40.00 s; planning time cold 1.49 s, with cached probes 0.00 s
- sequence: story_a 32.2-38.2, story_a 0.2-6.2, story_b 8.2-14.2, story_b 24.2-29.2, story_a 8.2-14.2, story_b 16.2-21.2, story_a 16.2-22.2
- left out story_a 24.0-32.0: Rejected – duplicate footage (looks like story_a 0.0-8.0 s, 1 of 64 fingerprint bits apart)
- left out story_b 0.0-8.0: Rejected – duplicate footage (looks like story_a 0.0-8.0 s, 0 of 64 fingerprint bits apart)
- piece story_a 32.2-38.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 1.00: brightness 114, sharpness 20.5)
- piece story_a 0.2-6.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- piece story_b 8.2-14.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 0.74: brightness 131, sharpness 5.8); Selected – unique footage (the closest earlier piece differs by 30 of 64 fingerprint bits)
- piece story_b 24.2-29.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 1.00: brightness 141, sharpness 78.3); Selected – unique footage (the closest earlier piece differs by 31 of 64 fingerprint bits); Selected – continues from the previous piece (same clip, similar brightness)
- piece story_a 8.2-14.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – unique footage (the closest earlier piece differs by 21 of 64 fingerprint bits)
- piece story_b 16.2-21.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length; Selected – high picture quality (quality 1.00: brightness 100, sharpness 44.3); Selected – unique footage (the closest earlier piece differs by 28 of 64 fingerprint bits)
- piece story_a 16.2-22.2: Selected – needed to maintain duration: limited footage, every usable shot is used at a longer length (picture flagged too dark (brightness 0)); Selected – unique footage (the closest earlier piece differs by 18 of 64 fingerprint bits)

### Story Order, 30 s asked
- plan identical to V5.4's planner: yes; 9 pieces, 30 s; review time 1.59 s
- sequence: story_a 0.2-3.2, story_a 8.2-11.2, story_a 16.2-19.2, story_a 24.2-27.2, story_a 32.2-35.2, story_b 0.2-3.2, story_b 8.2-11.2, story_b 16.2-19.2, story_b 24.2-30.2
- story_a 0.0-8.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- story_a 8.0-16.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- story_a 16.0-24.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- story_a 24.0-32.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- story_a 32.0-40.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- story_b 0.0-8.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- story_b 8.0-16.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- story_b 16.0-24.0: Shortened – 3.0 s kept of 8.0 s (existing proportional trim to fill the length)
- story_b 24.0-32.0: Shortened – 6.0 s kept of 8.0 s (existing proportional trim to fill the length)
- Warning – low-quality footage: too dark (brightness 0). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – abrupt visual transition: brightness jumps from 145 to 0 between 3.0 s and 6.0 s in the programme.
- Warning – low-quality footage: blurred (sharpness 0.0). Kept in its original position (Story Order does not move or remove footage for quality).
- Warning – repeated similar shots: looks like story_a 0.2 s at 0.0 s in the programme (1 of 64 fingerprint bits apart). Both kept, order unchanged.
- Warning – abrupt visual transition: brightness jumps from 0 to 122 between 6.0 s and 9.0 s in the programme.
- Warning – repeated similar shots: looks like story_a 0.2 s at 0.0 s in the programme (0 of 64 fingerprint bits apart). Both kept, order unchanged.

### One Block
- 9 pieces, 72 s (identical for strategy v54 and scored; not touched).