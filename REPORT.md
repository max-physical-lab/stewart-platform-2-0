# batch-1226 camera: #1939, #1903 and #1935 are fixed; #1938 is reproduced but not fixed on the branch, because its fix is in `control/`

Branch `cloud/batch-1226-camera`, tested at 2484375f8 on train-1225 0cd86b735. The train was rebased since (54aca3b42): same tree, and the four commits apply to it with the same patch id.

| issue | commit | before | now |
|---|---|---|---|
| #1939 | 15d4711dc `vision/sensor.py` | told of 0 of 9 pictures at 80 mm/s with 0.4 s searches, 160 with 0.19, 320 with 0.065, and at any speed with 0.846 | 6 to 7 of 9 in each of these; the cases that worked still give 8 |
| #1903 | c59658ecd (tests moved), 8ca4cb1b0 (engine) | the four flat-law flights kept in the issue: 3.052, 3.276, 2.309, 2.983 mm off the cone | 0.000 mm and no exit tick in all four |
| #1935 | 2484375f8 (tests only) | red on every run | green 4 of 4 before the last rebase, 1 of 1 at the tested commit |
| #1938 | none | the balance takes 0 of 9 told at 51 to 300 ms | `issue-1938.patch` beside this file: 8 of 9 |

Checks: `npm run lint` rc 0. cloudgreen, base train-1225: 40 files, 0 red. sp2-core and sp2-daemon suites green. No edge leads from Rust to the emulator tests (#1925), so I ran six by hand, all green: command_age, real_modes, balance_score, emucam, real_camera_fault, real_emu.

## What I decided
- **#1939.** Two sightings one ball can have made (size within a third, no farther than `V_MAX` for the smallest ball) give a line; the ball is told only when a later picture lies on it. Beyond the issue's suggestion, a picture over `HOLD` late is now looked for on its track too. Without that, searches over 0.5 s never end, even for a ball at rest. Such a picture still confirms nothing.
- **#1903.** The region has no clock any more. It ends when the board leaves On, which covers an emergency stop, a trip and a fault, and at a Stop, a Hold, a planned move, a lost link, a host stall and the next stream's word, as before. This also drops the 1 s lapse of a word no stream came for: every host stream names its cone or none, so no stream inherits one.
- **#1935.** Test defect, not product. The tape holds the daemon's filtered pose, 13.5 ms behind the table (0.06 mm here); delayed by that, they agree to 0.002 mm. "To the bit" is now tested on what the host asks (`test_script_pause.py`). The tape is held to bounds from the filter (0.027 mm) and the wire's 32-bit floats.

## #1938: what has to change in `control/`
`BallGate` and `BallSize` must know of the pictures without a ball. A sighting from the picture just before stands for 0.5 s, any older one for `GAP_S` as now; `Balance.frame` calls `missed(t)` on both when a frame has no pixel. The patch does this, with tests (29 green with test_ballgate and test_balance_stamp; no wider run). `test_after_a_gap...` needs one `missed` call, so its commit needs a `Test-changed:` line. It differs from the issue: past 50 ms one sighting within reach is taken, not two, because the tracker has already confirmed it. Whoever joins `control/` should decide that.

## Planted faults for a reviewer
I planted each of these; each was red. Engine faults: `region_ends.rs` unless named.

| fault | caught by |
|---|---|
| the drives going off, a Stop, a Hold or a planned move leaves the region (four faults) | a_region_does_not_outlive_its_stream |
| an expired target ends the region | a_balance_goes_on_in_its_cone_after_a_pause |
| a read missing for one tick ends it | the same |
| the next stream's word is not taken | a_region_ended_in_motion_leaves_the_chain |
| a stream starting from a hold takes no region | eight_edge_patterns_stay_in_the_ball (`tube_region.rs`) |
| a picture over `HOLD` late confirms, or is searched whole | test_a_slow_frame_does_not_lose_the_ball |
| the line is not kept | test_a_rolling_ball_is_told_however_long_a_search_takes |
| the line is kept from any outline, any size, or the biggest ball's reach | test_a_second_outline_no_ball_could_have_reached_... |
| told on the pair alone | test_outlines_on_no_line_are_never_a_ball_... |
| tape 0.05 mm beside, 150 ms late, 100 ms early, frozen 0.3 s, a crank 1e-7 rad off | test_routine_emu's timing test |

Worth trying, not planted: a lost link or a host stall that leaves the region (cases in a_region_does_not_outlive_its_stream).

## Issues opened
- #1949 (mid): a host stall ends the stream in the engine but not on the host, so that balance goes on without its cone. Host half from reading only.
- #1950 (low): the second gap written up in #1903 (`goes_straight` tests three points), so closing #1903 does not lose it.

## Not verified
- Nothing ran on SIM or REAL, or on a Mac. #1939 was measured with a scripted detector, not a slow camera.
- #1903's fifth flight (the law as bound on REAL, 2.147 mm) and its searches were not flown again.
- With three emulated runs at once the tape's tick times came up to 20 ms early against the run's clock. The #1935 test allows 50 ms (`CLOCK_S`); the cause is not isolated.
