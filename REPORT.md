SAME

`fix-blind` (`267bb617e`) balances as well as main (`f5337802e`) in the full simulator. With targets that come when they should, all 90 trials were good, on both versions, quiet and loaded.
With the exact command of the task (`--secs 30 --steps 5`) both versions end badly equally often: main 12 of 30, branch 12 of 30. Those bad endings are made by the test command on a simulator that cannot hold real time, not by the balancing: the last target is sent less than a second before the trial stops, and the trial stops with the ball still on its way. While a trial ran, no ball came nearer than 25 mm to the rail circle (120 mm).

## Table

`paced`: the simulator was asked for a speed it can hold on this machine and the targets came every 5.7 s of simulated time, as they would at full speed. `literal`: the task's command as written; the simulator ran at 0.33–0.40 of real time, so the targets came every 2 s or so of simulated time. `loaded`: 4 CPU burners at normal priority on 4 cores. All times are simulated seconds.

| | quiet, paced: main | branch | loaded, paced: main | branch | quiet, literal: main | branch | loaded, literal: main | branch |
|---|---|---|---|---|---|---|---|---|
| trials | 30 | 30 | 15 | 15 | 15 | 15 | 15 | 15 |
| ended badly (ball lost, or more than 20 mm from the target) | 0 | 0 | 0 | 0 | 4 | 6 | 8 | 6 |
| ball past the rail (120 mm) while balancing | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ball past the rail after the 30 s were over | 0 | 0 | 0 | 0 | 1 | 1 | 2 | 2 |
| ball lost off the plate (all of them after the 30 s) | 0 | 0 | 0 | 0 | 1 | 2 | 5 | 2 |
| passed the hub's own checks | 30 | 30 | 15 | 15 | 0 | 0 | 0 | 0 |
| longest hold within 20 mm, s (median) | 5.17 | 5.17 | 5.19 | 5.17 | 1.88 | 1.76 | 1.25 | 1.37 |
| all time within 20 mm of the target, s (median) | 25.5 | 25.5 | 25.6 | 25.5 | 19.2 | 18.8 | 16.5 | 16.6 |
| distance from the target at the end, mm (median) | 6.8 | 6.7 | 6.8 | 6.9 | 6.0 | 6.7 | 32.0 | 7.0 |
| farthest from the centre while balancing, mm (worst trial) | 85.9 | 85.5 | 85.5 | 85.3 | 86.9 | 86.3 | 86.7 | 94.6 |
| targets reached, of those that stood 1.5 s or more | 180 of 180 | 180 of 180 | 90 of 90 | 90 of 90 | 202 of 202 | 200 of 200 | 200 of 200 | 212 of 212 |
| time to reach a target (within 10 mm), s: median / slowest | 0.89 / 1.17 | 0.88 / 1.17 | 0.88 / 1.17 | 0.88 / 1.17 | 0.91 / 1.18 | 0.91 / 1.17 | 0.90 / 1.17 | 0.91 / 1.18 |
| overshoot past a target, mm: median / largest | 5.8 / 9.2 | 5.8 / 8.7 | 5.8 / 9.2 | 5.8 / 8.6 | 6.0 / 10.4 | 5.9 / 10.0 | 6.1 / 12.1 | 6.2 / 12.0 |
| camera frames missed, or without the ball, while balancing | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| link faults or lost links | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| trials with a host stall in the log (longest, ms) | 2 (44) | 0 | 1 (66) | 0 | 0 | 0 | 1 (44) | 2 (94) |
| late control ticks, % (median) | 0.03 | 0.02 | 0.00 | 0.00 | 0.11 | 0.12 | 0.58 | 0.63 |
| emulator pace asked → got (median), of real time | 0.25 → 0.25 | 0.25 → 0.25 | 0.15 → 0.15 | 0.15 → 0.15 | 1 → 0.40 | 1 → 0.40 | 1 → 0.33 | 1 → 0.34 |
| marked: the emulator fell behind the pace asked | 9 | 12 | 4 | 1 | 15 | 15 | 15 | 15 |
| `world_behind`, s: median / worst of the trials' maxima | 0.06 / 0.16 | 0.05 / 0.13 | 0.07 / 0.12 | 0.05 / 0.11 | 0.06 / 0.15 | 0.07 / 0.15 | 0.13 / 0.36 | 0.14 / 0.26 |
| busy cores of 4 / load (medians) | 2.2 / 3.0 | 2.2 / 3.0 | 4.0 / 7.3 | 4.0 / 7.3 | 1.3 / 1.4 | 1.3 / 1.3 | 4.0 / 5.7 | 4.0 / 5.4 |

Paired comparison (median difference, 95 % bootstrap interval, Wilcoxon test):

| branch minus main, pair by pair | quiet, paced | loaded, paced | quiet, literal | loaded, literal |
|---|---|---|---|---|
| bad only on main / only on the branch (McNemar, exact) | 0 / 0, p = 1.00 | 0 / 0, p = 1.00 | 3 / 5, p = 0.73 | 5 / 3, p = 0.73 |
| longest hold, s | +0.000 [-0.008, +0.000], p = 0.07 | +0.000 [-0.041, +0.000], p = 0.04 | +0.033 [-0.225, +0.200], p = 0.61 | +0.159 [-0.025, +0.201], p = 0.10 |
| time within 20 mm, s | -0.00 [-0.02, +0.02], p = 0.93 | +0.01 [-0.03, +0.02], p = 0.75 | +0.65 [-0.46, +1.32], p = 0.23 | +0.12 [-0.24, +0.59], p = 0.53 |
| distance at the end, mm | -0.1 [-0.2, +0.2], p = 0.56 | +0.3 [-0.3, +0.5], p = 0.26 | +2.6 [-0.3, +77.5], p = 0.21 | -0.3 [-70.3, +19.1], p = 0.78 |
| median time to a target, s | -0.001 [-0.003, +0.002], p = 0.75 | -0.000 [-0.010, +0.006], p = 0.73 | -0.000 [-0.008, +0.005], p = 0.41 | +0.001 [+0.000, +0.006], p = 0.22 |
| largest overshoot, mm | -0.0 [-0.3, +0.2], p = 0.83 | -0.4 [-0.9, +0.6], p = 0.31 | -0.2 [-0.6, +0.1], p = 0.20 | +0.3 [-0.4, +1.3], p = 0.36 |
| late control ticks, % | -0.004 [-0.012, +0.000], p = 0.15 | +0.000 [-0.008, +0.000], p = 0.16 | +0.001 [-0.046, +0.014], p = 0.82 | -0.023 [-0.114, +0.068], p = 0.69 |

The one p below 0.05 (longest hold, loaded and paced) has a median difference of zero and an interval that reaches only 0.04 s of 5.2 s; it is one of 28 comparisons made and too small to matter for balancing.

Time to reach each target (first within 10 mm), s, median (fastest–slowest):

| target | its distance, mm | quiet, paced: main | branch | loaded, paced: main | branch |
|---|---|---|---|---|---|
| 1 | 45 | 1.16 (1.15–1.17) | 1.16 (1.15–1.17) | 1.16 (1.15–1.17) | 1.16 (1.14–1.17) |
| 2 | 46 | 0.59 (0.50–0.59) | 0.59 (0.54–0.60) | 0.57 (0.50–0.59) | 0.58 (0.54–0.59) |
| 3 | 97 | 0.84 (0.83–0.88) | 0.84 (0.83–0.86) | 0.85 (0.83–0.87) | 0.84 (0.84–0.86) |
| 4 | 133 | 0.96 (0.95–0.97) | 0.96 (0.95–0.98) | 0.96 (0.95–0.97) | 0.96 (0.96–0.97) |
| 5 | 116 | 0.91 (0.90–0.92) | 0.91 (0.90–0.92) | 0.91 (0.90–0.92) | 0.91 (0.90–0.92) |
| 6 | 95 | 0.85 (0.84–0.86) | 0.85 (0.84–0.86) | 0.85 (0.83–0.86) | 0.85 (0.83–0.87) |

## The bad trials

### What happens first: the trial is over before the ball can arrive

`--steps S` sends a target every S + 0.7 s of **wall** time (`host/client/trials.py`), but `--secs 30` counts **simulated** time. At full speed the last target comes 2.2 s before the end, and the ball needs about 1 s. When the simulator is slower than real time the targets come closer together in the ball's time, and the last one falls anywhere, also just before the end. At the end the balancer is cut off and the plate goes level. A ball that has just been sent off then never gets its braking tilt: it is 20–134 mm from the target when the trial is scored, and it can roll over the edge 0.6–1 s **after** the trial.

Test that isolates it: same command, 15 s trials, last target 133 mm away and sent at a chosen time before the end. Control: the same targets at the same times, trial 3 s longer.

| last target sent before the end, s (main / branch) | trial | main: from target at the end, mm | branch | ball lost: main / branch |
|---|---|---|---|---|
| 0.19 / 0.19 | 15 s | 133 | 133 | no / yes |
| 0.40 / 0.45 | 15 s | 124 | 117 | yes / yes |
| 0.61 / 0.60 | 15 s | 82 | 89 | no / no |
| 0.79 / 0.79 | 15 s | 45 | 49 | no / no |
| 0.99 / 1.01 | 15 s | 9 | 6 | no / no |
| 1.30 / 1.35 | 15 s | 6 | 6 | no / no |
| 3.23 / 3.19 | the same schedule, trial 3 s longer | 6 | 6 | no / no |
| 3.40 / 3.40 | the same schedule, trial 3 s longer | 6 | 6 | no / no |
| 3.59 / 3.60 | the same schedule, trial 3 s longer | 6 | 6 | no / no |

Over all 168 trials: 32 bad, every one with its last target sent 0.92 s or less before the end. Of the 132 trials whose last target came 0.93 s or more before the end, none was bad.

Ruled out as the first event in every bad trial: late or missing ball sightings (0 of 583,516 camera frames missing or without the ball), link faults (0), a stall of the emulator or the hub (the few stalls logged were 44–94 ms and not near the end of a bad trial), the controller (every earlier target that stood 1.5 s or more was reached). I drew and read the recordings of the 24 bad `literal` trials with `bench.ballrun`.

### List

| trial | version | last target sent, s before the end | its distance, mm | ball from target at the end, mm | afterwards | targets reached before it | longest hold, s | emulator pace |
|---|---|---|---|---|---|---|---|---|
| u-000 | main | 0.21 | 116 | 116 | over the rail 0.95 s after the end, lost | 13 of 13 | 2.02 | 0.40 |
| u-001 | branch | 0.68 | 117 | 57 | stayed on the plate | 16 of 16 | 1.50 | 0.32 |
| u-005 | branch | 0.62 | 133 | 81 | lost off the plate | 12 of 12 | 1.96 | 0.43 |
| u-007 | branch | 0.06 | 95 | 95 | stayed on the plate | 14 of 14 | 1.69 | 0.39 |
| u-009 | branch | 0.00 | 95 | 134 | stayed on the plate | 12 of 12 | 2.16 | 0.42 |
| u-010 | main | 0.92 | 134 | 20 | stayed on the plate | 12 of 12 | 1.88 | 0.43 |
| u-010 | branch | 0.78 | 133 | 40 | stayed on the plate | 15 of 15 | 1.36 | 0.34 |
| u-012 | branch | 0.37 | 116 | 111 | over the rail 0.65 s after the end, lost | 13 of 13 | 1.76 | 0.40 |
| u-013 | main | 0.80 | 116 | 25 | stayed on the plate | 13 of 13 | 1.92 | 0.39 |
| u-014 | main | 0.11 | 117 | 116 | stayed on the plate | 13 of 13 | 1.98 | 0.40 |
| l-000 | main | 0.79 | 134 | 40 | stayed on the plate | 4 of 4 | 0.84 | 0.25 |
| l-000 | branch | 0.33 | 96 | 93 | over the rail 0.61 s after the end, lost | 11 of 11 | 1.05 | 0.27 |
| l-001 | main | 0.71 | 95 | 36 | stayed on the plate | 15 of 15 | 1.18 | 0.32 |
| l-002 | main | 0.73 | 96 | 32 | stayed on the plate | 14 of 14 | 1.17 | 0.31 |
| l-004 | main | 0.63 | 134 | 82 | lost off the plate | 6 of 6 | 0.89 | 0.25 |
| l-006 | main | 0.63 | 133 | 83 | lost off the plate | 15 of 15 | 1.15 | 0.29 |
| l-006 | branch | 0.38 | 133 | 127 | over the rail 0.57 s after the end, lost | 13 of 13 | 1.08 | 0.30 |
| l-007 | branch | 0.12 | 116 | 117 | stayed on the plate | 14 of 14 | 1.27 | 0.35 |
| l-008 | main | 0.41 | 117 | 106 | over the rail 0.68 s after the end, lost | 16 of 16 | 1.25 | 0.33 |
| l-010 | branch | 0.07 | 133 | 133 | stayed on the plate | 15 of 15 | 1.43 | 0.35 |
| l-012 | branch | 0.88 | 133 | 25 | stayed on the plate | 15 of 15 | 1.73 | 0.35 |
| l-013 | main | 0.27 | 133 | 133 | over the rail 0.68 s after the end, lost | 15 of 15 | 1.38 | 0.36 |
| l-013 | branch | 0.56 | 95 | 59 | stayed on the plate | 14 of 14 | 1.90 | 0.38 |
| l-014 | main | 0.47 | 96 | 75 | lost off the plate | 14 of 14 | 1.46 | 0.38 |

The other 8 bad trials are the ones made on purpose in the table above.

A second effect of the same mismatch: with a target every 2 s the ball can never stay 3 s near one, so `literal` trials always fail the hub's own "held" check here (0 of 60 passed, `paced` 90 of 90 passed).

### What this says about the trials on the Mac

The two bad ones look the same: 41 mm from the target is what a last target about 0.8 s before the end gives here (40 mm in l-000 main and u-010 branch), and a longest hold of 1.3 s is what a simulator at about a third of real time gives. That is a match, not a proof: I have no access to those recordings. To check, run `uv run python -m bench.ballrun NAME` there and look at `steps.each[].t_s`: targets about 5.7 s apart mean the simulator kept pace; a last one less than 0.9 s before 30 s is this effect.
On the real machine simulated time is wall time, so `--secs 30 --steps 5` leaves 2.2 s after the last target and this cannot happen.

## One odd trial, and a side effect of heavy load

In l-005 branch (loaded, literal) the plate wobbled at about 2.5 Hz for the whole trial, and the ball ran 8–15 mm past its targets instead of about 6 mm. It still reached every target and ended 15 mm away, so it counts as good.

What is known: in this trial the plate answered every new target about 50 ms later than in a normal trial. It is not the only one. Six of the 30 `loaded, literal` trials answered 22–98 ms late, three on main and three on the branch. They are also the six most restless ones, and all six are among the slowest (0.25–0.29 of real time). In the other 24, and in every `paced` or quiet trial of the table, the answer came within 14 ms of the median.

| trial | version | answers late by, ms | commanded tilt still moving before the next target, deg | pace |
|---|---|---|---|---|
| l-004 | main | 98 | 0.58 | 0.25 |
| l-000 | main | 70 | 0.55 | 0.25 |
| l-000 | branch | 52 | 0.34 | 0.27 |
| l-005 | branch | 46 | 1.32 | 0.29 |
| l-001 | branch | 22 | 0.22 | 0.27 |
| l-005 | main | 22 | 0.20 | 0.29 |
| median of the other 24 | both | 8 | 0.11 | 0.34 |

A replay of the hub's own balancer on the recorded frames fits this: for l-005 branch it fits best when the balancer is given a plate position about 65 ms old, for the three others I tried when it is fresh. So a starved computer adds delay between hub and daemon, and enough delay makes the plate wobble. **Not known:** which thread or queue adds it, and why l-005 branch wobbled more than main's l-004, which was later still. Nothing points to the branch, but one trial cannot exclude it.

## What the branch can change in the simulator

- **Clock change in the Rust daemon** (`ada36b4`): the only one of the four commits that can act in this test. It changes a result only when a reader of the clock file finds the file locked *and* has not looked for more than 1 s. I counted that in a scratch build of the branch's daemon, in 4 more `loaded, literal` trials: 3,144,255 reads of the clock, 408,818 of them with the file locked, the longest time without a look 0.02 s (14 ms before a locked read). The new line acted 0 times. (One of the 4 ended badly, with its last target 0.40 s before the end, like the others above.) So in trials like these the branch's daemon computes the same time as main's. Where it does act it can only make the daemon's clock read earlier, never later.
- **Moved code** (`9903a8d`): the same code in another file.
- **Ball tracker's prior** (`ba1804d`, #1927) and **priority of the camera process** (`267bb61`, #1928): **not covered by this test.** The emulated camera hands over ball positions, not pictures. A probe in the running hub showed that no `VisionSensor` was ever built, its prior was never asked for, and `vision.camd` was never loaded. Both act on the real machine only, so SAME says nothing about them.

The branch is not worse, so I did not test the four commits one by one.

## How it was run

- Quiet cloud machine: Linux, 4 virtual cores (Xeon, 2.1 GHz). Not a Mac.
- One worktree per version, each with its own build of the daemon. In every trial its bytes were read from the running process: main `783e03ca11fe…`, branch `de2a44eeea6f…`.
- One trial: a fresh hub (own port, own state folder), `power enable`, `sim place xy=40,20`, `mode balance --secs 30 --at 0,0 --steps S --record NAME`, `power release`. Order A B B A.
- Targets: `--steps` draws nothing at random, it is a fixed sequence; the recordings show the same targets in both versions.
- `literal`: S = 5, one hub at a time. `paced`: `sim timescale` 0.25 with S = 22.1 (quiet) or 0.15 with S = 37.3 (loaded), both hubs of a pair at once, after a check that both together hold that pace.
- A trial is marked "fell behind" if the hub had to lower the pace asked, the world stood 0.1 s or more behind, or the pace was more than 1 % short. No trial was dropped. Three partial runs were void for reasons outside the simulator and were repeated or left out whole: a first try at `loaded, paced` hit a time limit in my own script, and a first try at its last 5 pairs and one of the clock count ran at the same time by my mistake and fought over the same ports (that left two recording names taken, so the arm's last pairs are numbered 12 to 16).

Limits:
- This machine cannot run even one hub at real time (0.40 at best), so "loaded" and "quiet" here are both slower than a Mac that keeps up.
- The daemon ran with real-time priority on Linux; thread priorities on macOS could not be tested.
- The emulated camera's noise starts from the same seed in every trial, so the 30 pairs are less varied than 30 real ones.
- 0 bad of 45 `paced` trials per version still allows a true rate of up to about 6 %.
- The machine was idle before every trial (0.04 busy cores or less), except l-000 branch and some of the `loaded, paced` pairs, when I ran analyses at low priority beside them.

Script: `sim_ab.py` (`run`, `read`, `table`, `late`; its header says how).
