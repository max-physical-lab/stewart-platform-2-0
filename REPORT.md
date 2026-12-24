SHIP. No fault found through the lens `play`. Tip read: `e8c8bd7b3` (`origin/path-ladder`). Two tests added on `cloud/path-read-play` (`b663674a9`), nothing in the product changed.

`origin/path-ladder` has since moved to `e43ccd93f`. By reading, not by running: its two commits refuse a ramp under 0.04 s (every level has 3 s) and correct a docstring, so no level's path changes and these numbers stand.

## What the plate was told

Every tick, as a part of its bound (1 is the bound; no run went over). Rate is against the law's own bound where the plate is; its change against 2·ω·r on regular ticks and 4·ω·r over all of them; the crank as `guard_readings` reads it, of A_PLAN = 4943 deg/s².

| Where | Runs | Tilt / cone | Tilt rate | Change, regular | Change, all | Crank deg/s² | Crank deg/s (of 937) | Ticks over A_PLAN |
|---|---|---|---|---|---|---|---|---|
| Simulator, F1 to F17, 3 seeds each, left alone | 51 | 1.00 | 1.000 | 0.64 | 0.32 | 1423 | 56 | 0 |
| Simulator, F9 to F12 and F14 cut by an end, a target, a Stop, a ball taken and put back on the far side, late ticks | 25 | 1.00 | 1.000 | 0.61 | 0.40 | 1770, a Stop's brake 4002 | 57 | 0 |
| Point ball inside a rail, F1 to F17, 20 seeds each, cut at any moment, stalls up to 150 ms | 340 | 1.00 | 1.000 | 0.89 | 0.44 | 2021 | 57 | 0 |
| Emulated hub, command line: what the daemon sent, from the tapes of F6, F9, F10, F11, F12, F14, F17 | 7 | - | - | - | - | 2382 | 56 | 0 |
| Emulated hub, paths cut short or left alone after a refused order | 15 tapes | - | - | - | - | 1933 | 57 | 0 |

Around each event in the simulator, 30 ms before to 120 ms after (the largest of all runs there):

| Event | Step of the law's answer u, mm/s² | Tilt rate | Its change | Crank deg/s² |
|---|---|---|---|---|
| start | 238 | 0.27 | 0.39 | 838 |
| push | 1921 (by design) | 0.93 | 0.47 | 1016 |
| turn, stop, go on, change | 488 | 1.00 | 0.75 (a late tick in it) | 1770 or less; a Stop's brake that fell there 4002 |
| shrinks | 240 | 0.92 | 0.43 | 891 |
| end of the path | 338 | 0.61 | 0.48 | 998 |
| ended early by `end` / by a target | 687 / 369 | 0.82 / 0.51 | 0.60 / 0.42 | 1292 / 970 |
| ball found again on the far side | 2294 | 0.74 | 0.48 | 1031 |

The step of u at a push is harmless: the shaper turns it into a tilt rate of at most 0.93 of the bound and a crank acceleration of a fifth of its room.

## How the levels end

- **Simulator:** F1 to F13 pass 3 of 3 (rms 2.8 to 10.0 mm), F14 to F17 fail 3 of 3 at the rail. The ball is at rest 0 to 6 mm from the centre after every pass and the plate is level.
- **F14 to F17 always fail while the path still grows** (at 2.0 to 2.9 s of its 3 s), here and on the hub, so they never reach a lap at full size. The growing path asks for more than the full one: F14 5743 mm/s³ of tilt rate against 5049 (14 % more), F17 7 % more. The comment on F14, "as fast as it may", is true of the full circle only. The machine is in no danger, so it is no reason to hold the change back, but these levels measure the growth, not the lap; a longer growth would show the lap.
- **Hub:** F6, F9, F10, F11, F12 pass; F14 and F17 fail with "at the rail" at 2.4 s and 2.0 s. No trip and no fault of board or daemon. After each the machine was on, idle, the plate within 0.6° of its base (the level it had learnt), and the ball, where there was one, at rest.
- **At the rail for seconds** (the simulator's plate has no rail and the ball falls off, so this is the point-ball bench: up to 11.7 s at the rail, up to 0.1 s at the rate bound): the bounds hold, the plate goes to rest every time. After more than 2 s at the rail (43 runs) the level it learnt was off by at most 84 mm/s² (0.8°), no worse than the worst run of all (99 mm/s²).

## Interrupted

| By | Result |
|---|---|
| a target | Refused by the hub while a test runs. Given to the law directly: bounds hold, the ball rests at the target, then home. |
| `end`, a page that leaves (hub: F12 1.4 s after a push, F14 with its ball already gone) | The ball is put down 4 mm from the centre, plate level. |
| `mode idle` by the test's own page, a Stop, a `move` | Held or braked at once, word "stopped", a void run, and the ball rolls off the tilted plate. That is how every Balance is stopped, not new here. |
| the same orders from another client | Refused while the test's page has the lease (a Stop is taken). |
| ball taken | The run goes on, void where the camera missed too much. Put back on the far side of F9 or F14, the ball can be thrown off; the plate stays within its bounds. |

**Pushes told** (`ballplay`): each once, in order, with the right speed. On the hub at 5.003, 9.001, 13.000, 17.001 s for 5, 9, 13, 17. After a stall, at the first tick that comes. A lost ball changes nothing. The verdict reads its times from the path, so a late word does not shift it.

F1 to F6 against `control/reference.py` of 3591f6119: 7,344,000 numbers, 0 differ.

## Added

`tests/test_ballplay.py`, 26 cases: a push is told once when its tick is late or the ball is lost; the plate stays inside cone, rate and change of rate for `back`, `stop`, `change`, `push` and the fastest level, each left alone, given a target, ended, blinded and with the ball on the far side. They pass on the tip as it is (a gap in the tests, not a fault). Each of 7 faults put into `ballplay.py` and `balancer.py` turns them red. The file: 76 passed. `npm run lint`: rc 0.

## Decided, and different from the brief

- The simulator's runs of a level that fails were stopped 1.5 s after the ball fell; four (F17 three times, F16 once) ran their whole length first and ended level.
- In 3 of the 340 bench runs the ball was not brought home, none by a fault of the path: two were pushed at 900 mm/s 10 ms before the end, one was still out of sight at the end. Two more, F13 and F14 ended early under several stalls of up to 150 ms a second, ran out of the 5 s the end may take; without stalls none did.
- Ten bench runs with a lost ball were first wrong through my own bench (it let go of its rail) and all 41 of that kind were run again; the table has the second set's bounds and the first's.
- In the law alone, `Play` goes on telling pushes after a target has replaced the path. The hub refuses that target, so it cannot be reached.

## Known before, not reported again

A `move` that replaces a recorded test left every later recorded test refused ("another recording holds the ESP's AUX lines"): #1955, open. I met it once, on F10.

## Not verified

- The real machine: its rail, its drives, its camera.
- F13, F15 and F16 on the hub, and more than one seed of each level there.
- Balls other than the tennis ball.
- The hub's clock ran at about 0.4 of real time here, so this says nothing about the load on the real host.

Scripts: `review-scripts/play/` (`told.py` simulator, `fast.py` bench, `cli.sh` and `cut2.py` hub, `tapes.py` what the daemon sent).
