SHIP (lens `region`, tip 2fe01ede6): everything that must end a cone ends it for every stream the host can send. Take `cloud/balance2-region` with it: it closes one small gap in the new code and adds tests for three faults nothing caught.

I read and ran f5fb5d7cc. The branch was rebased to 2fe01ede6 while I worked; the two trees are identical, so all of this holds for it.

## What to take

`cloud/balance2-region`, two commits on 2fe01ede6. `npm run lint` is green, and all 521 tests of `sp2-core` and `sp2-daemon` passed.

| commit | what |
|---|---|
| d852195c4 | The gap below. `note_board` asks what the board says now and keeps no state of the tick before: 4 lines fewer in `tick.rs`, its size baseline lowered from 549 to 545. |
| b705c5698 | A test only: a stream that starts during the last one's brake. |

**The gap.** The engine dropped the cone where the board went from On to something else between two ticks. Two orders of events hide that step:

- an emergency stop on the very tick that first reads the board off;
- a tick with no status, then the drives off.

The old cone then stood for the next stream that names none (4.5 mm from where it belongs in the test). **Nothing served today reaches it**: `RtRunner` names a cone or none for each stream mode, and the daemon has no status only when the link is down, which ends the cone anyway. So it is no reason to hold the train.

## What was run

Random orders of 17 events against the engine: Stop, Hold, drives off, emergency stop, trip, lost link, host stall, planned move, silence of up to 3 s, changed calibration, a new stream in motion, a word with no stream, and others, with ticks on time, late and at any spacing. Beside the engine runs a twin that is told the right cone before every target. A wrong cone moves the two apart. Runs are 8 s.

| | old tree | tip | tip + commits |
|---|---|---|---|
| **as the host does it: every stream named** | 240 | 240 | 480 |
| runs apart from the twin | 15 | **0** | **0** |
| trips not put in | 0 | 0 | 0 |
| refused targets | 33 | 33 | 76 |
| ticks outside what is certified, by my own reading | 0 | 0 | 0 |
| most the board would read, deg/s² (budget 4398, guard 5000) | 4287 | 4287 | 4327 |
| **harder than the host: some streams go on unnamed** | 160 | 160 | 400 |
| runs apart from the twin | 51 | 7 (the gap) | **0** |

- The first 240 seeds are the same in all three columns, and there the refused targets are the same 33. Targets are refused while a stop still brakes or the drives are off.
- The harder set trips 33 times in the last 240 runs, the same in the twin. All 33 follow my injected missing read in motion. The daemon does not pass such a read on: it ends the link on a stale status while the board is on.
- In that set streams that jump anywhere with no cone also leave the chain (437 ticks, 6.6 mm) and once read 4429 deg/s². The twin does the same, and no host stream is like that.

## The case to read first: a stream that starts off the cone while an old one stands

- **Which bound.** The old cone goes out of force at once (`certify`). The new stream is aimed along its chain, never straight at its target, until the plate stands still at the end of the chain. Only then is its own cone taken.
- **Which budget and speed.** Until then those of the old stream, each step proved at the pose it is made at. A cone's budget therefore lasts into a stream with none, by design; the board read stayed under the budget and nothing tripped.
- **Another calibration or level.** The cone is a set of plate poses, and the calibration is taken off the cranks after it. A change ramps in and does not change what the cone vouches for; with changes of up to 0.7 deg a crank in the runs, engine and twin stayed the same. A new level or ball is a new Balance, which names its own cone.

## Faults put in

24, one at a time, in the code with my first commit, against the tests of `sp2-core` (`mut_region.py` has the list). The tests that were there caught 21. The three that lived each have a test now, red with the fault and green without:

| lived | test now |
|---|---|
| a tick with no status ends the cone | `a_balance_goes_on_in_its_cone_after_a_pause` |
| only a board that is Off ends it, not one in Fault | `a_region_does_not_outlive_its_stream` |
| a brake is taken for a hold when the next stream starts | `a_stream_that_starts_during_the_brake_goes_on_from_its_speed` (30000 deg/s², a trip) |

| caught by | faults |
|---|---|
| `a_region_does_not_outlive_its_stream` | cone kept after a Stop, a Hold, a planned move, the drives off; board never noted; "none" does not replace; new word never taken at rest; last gains kept |
| `a_balance_goes_on_in_its_cone_after_a_pause` | a missing read ends it; an expired target ends it; word taken once |
| `a_region_ended_in_motion_leaves_the_chain` | old cone stays in force; coordinates changed in motion; never certified while under way |
| `the_filter_goes_straight_only_inside_the_region` | another cone taken for this one |
| `a_region_is_not_taken_with_corners_ahead` | new word with corners ahead |
| `a_real_balance_stream_is_followed_without_falling_behind` and others | word ignored; cone's gains not taken; filter not reset; time of the target not kept |
| `the_followed_commands_age_counts_on_past_...` | expired flag stays |

## Seen, not new

- **#1969** (filed, low): `tube_exits` counts the end of a brake on the cone a stream has just left. All 338 exits in the 240 runs were that, on the old tree too; the plate was where it was certified to be.
- After a daemon stall of 250 ms or more a balance goes on without its cone: #1949, still so.

## Decided, and different from the brief

- `ends.rs` is a second program in the last reviewer's bridge, not another bench.
- My first report said 7 runs apart; that was the harder set. As the host does it the tip has none.

## Not verified

- REAL, and the emulated hub: this lens ran on the engine, with a plate that follows its command exactly.
- Whether the host ever starts a stream inside the last one's brake.
- A trim drop and a camera recovery were not among the random events. A trim drop has unit tests; a recovery starts as a planned move does.
- `docs/pitfalls.md` and the vision commit c5b735f5a: the first read, the second not (not this lens).

## Run it again

Put `ends.rs` and `probe.rs` in `src/bin/` of `review-scripts/balance-engine/bridge` (branch `review/balance-engine`), build it against each checkout as `br_new`, `br_old`, `br_tip`, then `HOST_WAY=h python3 ends.py 240 8 tip old`; without `HOST_WAY` it is the harder set. `TRACE=1` on one seed tells its events. Paths at the top of each file are this machine's.
