FIX FIRST: one small fault in the vision, fixed by the one commit on `cloud/balance2-silence`; with it, SHIP (lens `silence`). It does not endanger the machine: it takes a camera gap of about half a minute or more while the ball comes nearer the lens, and the balance then has no camera.

Read and run: f5fb5d7cc. The train was rebased while I worked; its new tip 2fe01ede6 has the same tree, byte for byte, and `cloud/balance2-silence` (b2ba5b488) stands on it.

## The fault

| | |
|---|---|
| What | After a long camera gap the vision thread ends with an OpenCV error, or by lack of memory. The session then has no camera until it is opened again (`RealSensor.fault` is kept). |
| Why | Since the #1939 fix a ball is looked for on its track however late the next picture comes. Its **size** is carried on too, without a bound. The detector refuses a ball of about 38 000 px. |
| Made to happen | The real detector, 120 pictures/s, a ball growing 11 px a picture (so about 29 s of gap are enough), then a gap of 60 or 200 s: dead in 4 of 4. The old tree at 60 s: alive in 2 of 2. With gaps of 1 and 5 s, or a ball at rest: alive in every run. |
| Fix | The size looked for stays within a third of the last one, what the next sighting may have and still be the same ball. One line and a test that was red before it; the 60 and 200 s runs then live. |

## Does the plate stop, and does the balance come back

**The engine alone**, 60 host silences of 0.1 to 5 s in each of 30 cases (1800), against 20 a case on the old tree. Cases: a REAL balance, a path near the cone's edge, a push; five kinds of tick spacing; with and without a cone.

| | cone, this tree | cone, old tree | no cone, both |
|---|---|---|---|
| trips, refused targets | 0 | 0 | 0 |
| tube exits (ticks) | 0 | 14 | up to 946 a case (#1810) |
| most the board read, deg/s² (guard 5000) | 4003 | 3320 | 1132 |
| furthest off the cone, mm | 0.000 | 1.7 | - |
| at rest after the last target ran out | 43 ms | 43 ms | 231 ms |
| behind the targets 1 s after they return, mm (ball metric; balance and path) | 0.3 to 5.6 | 18 to 127 | 18 to 129 |

The last row is what #1903 was about, and it is gone.

**On the emulated hub** (daemon, board firmware, ball), a ball test each time, the silence in its middle:

| Silent | s | Ends | After it |
|---|---|---|---|
| host, or only its targets: G2, H2, F3 | 0.1, 0.3, 0.5 (8 runs) | test passed | - |
| the same | 0.7, 1, 1.5, 5 (4 runs) | void, "no newer command reached the plate" | held, drives on |
| camera: H2, F3 | 0.3 | test passed | - |
| the same | 0.5, 1.5, 5 (5 runs) | played to its end; void, "the camera had the ball N % of the time" | ball left within 6 mm of the centre |
| the page leaves and another leads 0.2 or 3 s later; also with the targets silent for 0.3 s | 5 runs | void, "no longer leads" | ball at rest within 9 mm |
| the daemon | 0.05 | test passed | - |
| the daemon | 0.1 to 0.3 (6 runs) | void, "the machine left `on`" | **stopped: needs an Enable** |

- No trip in any run, and the plate stood still afterwards. The next balance ran on its request alone, except after a daemon freeze.
- While the plate is held at the tilt it had, the ball rolls away. That is the hold's design and is not new.
- **A daemon frozen for 0.1 s or more stops the machine**, because its STATUS is then too old to drive on. That is the known limit of #1699 and this range does not touch it. So here a person is needed.
- This agrees with closing #1949: no daemon freeze of 0.1 s or more left a balance going on without its cone.

Without a cone (it was taken away by hand; a ball test always has one): 0.3 s passed on F3. On H2, 0.3 s of lost targets at the push lost the ball, and the test says "failed", not void. G2 with a camera gap of 0.3 s also failed, 1.2 mm over its mark.

## Seen, not a fault

- After a gap of over 0.5 s the ball is looked for where its last speed points, with the faint edges only a track may use (#1032). On nine pictures (one drawn, eight from the repo), 5 of 1350 random places gave a false outline. It must still be seen twice and pass the ball gate. In 60 gaps on each of three pictures both trees told the same number of false balls.
- A cone outlived the drives going off on the very tick of an emergency stop. The `region` lens found it too and closes it on `cloud/balance2-region`, for more cases than I had; I dropped my commit.

## Checks

| Check | Result |
|---|---|
| `npm run lint` (f5fb5d7cc with my two commits, before I dropped the engine one) | rc 0 |
| `test_vision_sensor` | 56 passed |
| `test_silence_hold_watchdog`, `test_script_pause`, `test_balance_target`, `test_command_age_emu` | 22 passed |
| `region_ends`, `tube_region` | 12 passed |

## Decided, and different from the brief

- Silences on the hub are counted in the machine's time; a frozen daemon also slows the emulator, so its 0.1 s took about 0.5 s of the wall's.
- A path and a push at the hub are F3 and H2 (H3 for the daemon), cut to 9 and 13 s.
- No mutants: the brief asks them of the other lens.

## Not verified

- REAL, the SIM hub, and a real camera that stalls.
- A daemon frozen for more than 0.3 s, and a stall of its tick thread alone.
- One to three runs a case on the hub. Two runs whose ball had rolled off the plate ended in an error of my script before they printed (targets silent with a change of page, 3 and 5 s); they are not counted.
- The emulator's camera has no pictures, so the detector was run on drawn ones.
- Lint was not run again on b2ba5b488 itself.

## Run it again

`review-scripts/balance2-silence/`: `silence.py TEST KIND cone|nocone SEED SECONDS...` from the repo's root (a hub each); `gapcam.py TREE`; `accept.py`. `zz_silence.rs` goes into `rtcore/crates/sp2-core/tests/`; it needs a `Bench::tick_with_(dt)` that calls `tick_with(dt, On, |_| ())` and a bench that does not assert its guard. `SIL_N` is the flights a case.
