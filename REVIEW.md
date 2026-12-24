# Review of the balance's host side

Reviewed: `fix-tubelag` at d3cb71e, the Python that feeds the path. The known fault (the 5 % share in `plan()`, issue 1911) is taken out **in the
bench only**: "fair" gives both axes 1/√2 of every limit; "straight" is the one-dimensional way that issue 1911 names as its fix. No product file is
changed on this branch.

**In short.** With that fault out, the clean pattern never touches the edge: 0 of 200. Push the ball once during the move, at 150 mm/s, and it touches in
30 of 206. Two parts carry it there:

1. **The way.** It still leaves the plate when it is planned while the plate is tilted, also with the fix that issue 1911 names.
2. **The bias.** The filter takes a short push for a lasting one, and the law goes on tilting against it.

On the same 96 pushed moves: as it is 14 contacts; the way mended 4; the bias left out 2; **both, 0**. The daemon follows the law about 40 ms late, which no
simulator run shows, and that adds contacts (finding 3).

A **contact** is the ball's centre 125 mm or more from the middle, read from the simulator's truth. A **move**: target out by 40, 60, 80 or 100 mm,
back after 1.2 s, one every 5 s, directions a golden angle apart, the bench's tennis ball. A **push** is a force of 0.1 s that gives a rolling ball
150 mm/s, at a random moment of the move's first 2 s, any direction. Counts are from the repo's full simulator; "light" marks a quicker stand-in (last
section). The daemon is in a run only where the text says so.

## Counts

| "fair" way | contacts | lost |
|---|---|---|
| target out and back | **0 of 200** | 0 |
| the same, 1 of 5 camera frames missing | **0 of 200** | 0 |
| the same, with a push | **30 of 206** | 26 |

By radius, with a push: 40 mm 6 of 51, 60 mm 7 of 51, 80 mm 4 of 51, 100 mm 13 of 53. Ten more moves are left out: each began in the loss before it, because the
bench puts the ball back on a plate that may still be tilted. Overshoot of the clean pattern, p50 / p90 / max: out 1.4 / 1.7 / 2.1 mm, back
1.7 / 2.0 / 2.3 mm; with frames missing 1.3 / 1.9 / 2.3 and 1.7 / 2.0 / 2.4 mm. Unknown balls, level errors and cameras (drawn per run as
`evals/randomballs.py` does), clean pattern: 0 of 48, 111 mm at most.

The same first 96 moves with a push, the parts changed for the whole run:

| | contacts | which |
|---|---|---|
| "fair" way | 14 of 93 | |
| the straight way, not walked where it strays 10 mm | 4 of 96 | 39, 63, 67, 71 |
| "fair" way, the law reads no bias | 2 of 94 | 52, 73 |
| **both** | **0 of 96** | 123 mm at most |
| for scale: the branch's own `plan()`, first 48 | 8 of 44 | ("fair": 5 of 46) |

"Strays": farther than 10 mm from the segment between the way's start and the target.

### Every contact again, one part changed at a time

The runs that touched among the first 200 moves (28 contacts), run again (`rerun.py`). Numbers: how far out the ball went, mm; * a contact (no number: gone).

| part changed | 5 | 18 | 23 | 24 | 39 | 52 | 57 | 60 | 63 | 67 | 71 | 73 | 78 | still | new |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **no way** (the target steps) | 67 | 95 | 104 | 68 | 134* | 47 | 88 | 56 | 102 | 141* | 118 | 67 | 105 | **2** | 2 |
| **a way that strays is not walked** | 59 | 92 | 97 | 100 | 130* | 48 | 87 | 54 | 137* | 110 | 139* | 64 | 104 | **3** | 0 |
| **the law reads no bias** | 91 | 85 | 89 | 40 | 124 | * | 82 | 48 | 97 | 99 | 100 | * | 101 | **2** | 0 |
| the filter told the truth (position, speed) | 97 | * | 109 | 88 | * | * | 114 | 59 | * | 106 | * | * | 103 | 6 | 0 |
| the way starts without the bias | * | * | 98 | * | * | * | 87 | 118 | 138* | 107 | 133* | * | 104 | 8 | 0 |
| tilt rate × 1.5 | 139* | * | * | 82 | * | * | 139* | 81 | * | 102 | 132* | * | * | 10 | 0 |
| tilt cap × 1.3 | * | * | * | * | * | * | * | * | * | 102 | * | * | * | 11 | 0 |

| part changed | 94 | 107 | 112 | 115 | 128 | 133 | 139 | 141 | 147 | 149 | 162 | 167 | 183 | 191 | 196 | still | new |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **no way** | 98 | 121 | 44 | 134* | 46 | 89 | 110 | 73 | 140* | 65 | 113 | 105 | 117 | 135* | 47 | **3** | 1 |
| **the law reads no bias** | 88 | 109 | 40 | 125 | 120 | 84 | 101 | 64 | 101 | 60 | 102 | 87 | 106 | 122 | * | **1** | 0 |
| the way starts without the bias | * | * | 45 | 134* | * | 88 | * | * | * | 108 | * | 91 | * | 127* | * | 11 | 0 |

(115 without the bias: 124.9 mm, just short of a contact.)

- **20 of the 28 go wrong at the return (1.2 s), when the way is planned**: its own path peaks 127 to 413 mm out, and the ball touches 0.4 to 1.0 s later. With no way
  walked, all 20 stay on the plate.
- **The other eight go wrong at the push**; their way stays on the plate. Seven are on the way out to 100 mm (39, 63, 71, 115, 139, 147, 191), one just after the return
  (67). With the law reading no bias, all eight stay on the plate.
- In 39, 115 and 191 there is next to no room: the push ends with the ball 72 to 99 mm out, rolling out at 243 to 294 mm/s. From a level plate it would need
  52 to 69 mm to stop at the law's tilt rate, and it has 27 to 53 (`brakeroom.py`). Without the bias the three stop at 122 to 125 mm. Without a rail,
  100 mm is too far out for a target while anybody may push the ball.

## High

### 1. A way is planned from a tilt it cannot take off in time, and nothing looks at where it goes

`control/balancer.py:240` `_way` starts it from `self.a + est["bias"]`; `control/pointplan.py:37` `plan` never asks where it goes.

With both axes given their full share the way still leaves the plate, because it may take off the acceleration it starts with only at 0.4 of the tilt rate
(1880 mm/s³). From the middle at rest, starting with 800 mm/s² (7° of tilt) it peaks at 193 mm, with 1000 at 378 mm (`wayreach.py`). The law follows the
way, so the ball goes there.

**The fix issue 1911 names does not close this.** The straight way has the same fault along its own line: from 60 mm out with 1000 mm/s² toward the
target it runs 129 mm past the middle. It needs a check of where the way goes as well.

- Case: move 18 (80 mm, push at 0.87 s). At the return the plate gives 1047 mm/s²; the way planned there peaks at 261 mm; contact 0.69 s later.
- One part changed: a way that strays 10 mm is not walked (the law steps, as where `plan()` finds none): 13 contacts become 3, no new one. The straight way with that rule: 14 become 4 in the 96 moves,
  and those four are finding 2.

### 2. The filter takes a push for a bias, and the law goes on tilting against it after it is over

`control/estimator.py:43` `KFSpec.bias_walk` = 500 mm/s² per √s; `control/balancer.py:252` `_want` (`- b`, and `K[2]`, `K[3]` on tilt + b).

A push of 0.1 s reads as a bias of up to 860 mm/s² against a plate that has none. The law tilts up to 11° against it while the ball is already free, and
the ball is thrown the other way at up to 290 mm/s.

- Case: move 63 (100 mm, push at 0.49 s against the way, ball 25 mm out). Bias −861 mm/s² at 0.69 s, tilt 9.9° at 0.79 s, 260 mm/s at 0.99 s, contact at
  1.15 s.
- One part changed: the law reads no bias. 28 contacts become 3, no new one. On 63, 67, 71, 139 and 147, each in a run of its own (`single.py`): as it is 4 of 5
  touch, no bias **0 of 5** (102 mm at most), bias cut at 300 mm/s² 2 of 5; the filter told the true position and speed 4 of 5; tilt cap × 1.3 4 of 5.
- Leaving the bias out is not the fix: the ball then rests 10 to 12 mm beside the target. A slower one goes most of the way. `bias_walk` 100 instead of 500, first 48
  moves: 2 contacts (5, 39) instead of 5; with the stray rule 1 (39). The price: the ball ends each move 3.6 and 4.8 mm beside the middle instead of 1.8 (medians; at worst 15 mm instead of 8).

### 3. The daemon follows the law 35–40 ms late; the simulator has no daemon, and the law is not told

`rtcore/crates/sp2-core/src/engine/modes.rs:437` `v_env`; `rtcore/crates/sp2-core/src/tag_grid.rs:47` `filter_spacing_window`;
`host/session/simtrial.py` (no daemon); `host/machine/balllag.py:26` (the law is told 5.4 ms, the drives alone).

The daemon's filter takes every new target as a place to stop, so while the tilt moves at v it stays v²/2a behind. `a` is what is left of the crank
budget when a stop has to hold for ticks of 0.62 to 25 ms: 350–750 deg/s². At 51.5 deg/s and 626 deg/s² that is 2.1°; the trace shows 2.2°.
This is inside the certified cone with 0 tube exits: it is not the fault this branch fixes, it is what is left after it.

| the daemon's engine, targets at 114 Hz (`enginelag.py`, `engineparts.sh`) | late by |
|---|---|
| as on this branch | 40 ms |
| stop planned for a steady tick | 30 ms |
| that, and the law's own crank budget (4900 deg/s²) with 1800 deg/s² an axis | 22.5 ms |
| the filter alone, no stop rule | 17.5 ms |

What it costs, first 48 moves with a push, the straight way that must not stray, the law at 120 Hz as on the machine (`trips.py`):

| | contacts |
|---|---|
| no engine | 1 of 48 (39) |
| the engine as on this branch | **4 of 48** (3, 24, 39, 45) |
| the engine that is 22.5 ms late | 1 of 48 (39) |
| the engine as on this branch, and the law reads no bias | 1 of 48 (39) |

The clean pattern stays at 0 of 48 with the engine. The changed numbers are a measurement, not a proposal: the window is there so that a late tick can
still stop.

## Medium

### 4. A target set again while the ball is still braking sends it off the plate

`control/balancer.py:209` `set_target` makes a new way due even for the same point; the way then starts from the braking tilt (finding 1).

A flick of 300 mm/s from the middle, target the middle. Left alone: 0 of 12 touch. The same target set again 0.05 s later: **12 of 12**; 0.4 s later: 5 of 10. One part
changed: a way that peaks past 120 mm is not walked, 0 of 12 and 0 of 12; the straight way, 0 of 12 and 0 of 12. A flick of 200 mm/s: 0 of 12 in every case.

### 5. A ball held for a moment is thrown over the opposite edge when it is let go

The same part as finding 2. A ball held still reads as a bias equal and opposite to the tilt, 63 % of it after 0.12 s (`filterprobe.py`), and the law
asks for more tilt. Held 1 s and let go: from 100 mm 8 of 8 off the plate, from 60 mm 8 of 8, 0.5 s after the release. The law reading no bias, from 100 mm: 0 of 12, back
within 20 mm after 0.44 s.

## The ball at the edge (question 3)

With a rail in the bench (a spring at 125 mm). Yes, the law brings the ball back, in 0.7 to 2.8 s. The bias does wind up (to 3400 mm/s²), but what holds the ball there is
the way.

| 12 each | at the edge (123 mm or more), median (range) | within 20 mm for good after |
|---|---|---|
| found at rest 124 mm out | 0.21 s (0.19–0.23) | 0.68–1.35 s |
| hard hit (flick of 800 mm/s), no new target | 0.07 s (0.06–0.09) | 0.78–1.42 s |
| the same, the bias read as 0 at the edge | 0.07 s (0.06–0.11) | 0.78–1.46 s |
| flick of 300 mm/s, target set again 0.05 s later | 0.94 s (0.12–1.57) | 1.86–2.83 s |
| the same, the bias read as 0 at the edge | 0.86 s (0.10–1.15) | 1.85–2.51 s |
| the same, the way dropped at the edge | 0.43 s (0.08–0.54) | 1.53–1.81 s |

`control/balancer.py:283` drops a way only when the ball is lost, so a way that leads past the edge goes on pressing the ball against it. Without a rail every
one of these but the first is a dropped ball.

## Low

- `control/balancer.py:283`: a ball unseen for 0.6 s from 0.35 s after the move's start is planned for again when it is found: 3 contacts of 48 (light); no way 0, straight way 0.
  Levelling twice as fast makes it worse (6 of 48).
- `control/balancer.py:215` `set_reference` leaves a way being walked in place, and `_want` prefers the way: the path is never followed (10 s later the
  law still stands at the way's end, `directcalls.py`). No caller in the host does this today.

## Looked at, no fault found

Contacts of 48 moves each, light: every frame twice 0; 1 frame in 5 20 ms late 0; ball unseen for 0.2 s 0, for 0.45 s 0; level error (1.5, −1)° 0. The estimator with 1 of 5
frames missing: rms 0.48 mm and 7.4 mm/s against 0.44 and 7.0. Late frames cannot come out of order: `vision/sensor.py` clamps their stamps.

Suspected and not so: the engine's 900 deg/s² an axis alone, its crank budget alone, its filter's 135 rad/s alone (each changed alone, the lag's cost stayed); that
the way's clock running on after a push is the cause (planned again at 20 mm off: 2 of 5 still touch, one of them fine before).

## Which test should have caught it (question 4)

None could. Each half exists, never both together, and none counts the edge:

- `evals/scenarios.py:59-72`: `flick` and `push` without a new target; `retarget` and `reach` from 1 s of rest, without a push.
- `evals/steps.py` and `evals/randomballs.py` hold every point 3 and 4 s, so each move starts from rest; their score has no largest radius.
- `tests/test_pointplan.py:23-45` is the nearest: one start moves and accelerates. It checks the way's bounds and its end, not where it goes. Its own start already strays 28 mm from the
  segment (76 mm at the 1880 mm/s³ the law uses; the test has 9000). With 300 mm/s² across the way instead, the way strays 174 mm even with the test's numbers, and the test passes (tried).
- `tests/test_balance_target.py:61` sends the target out once, from rest, one seed; `tests/test_balance_control.py:82` flicks without a new target.
- The REAL pattern is `host/client/trials.py:145` `disturb_loop` (out, back after 1.2 s); the simulator has no such loop.

**Adding the pattern alone is not enough**: with the branch's own `plan()` it gives 0 contacts of 48, 102 mm at most, because a ball nobody touches is
almost not accelerating sideways at the return. It needs the push as well: then 8 of 44.

## How to run it again, and what the numbers cannot say

    uv run python review-scripts/rvbench.py --sets '{"push150": {"v": {}, "shove": 150}}' -n 200 --per 8 -j 4 -o out.json
    uv run python review-scripts/recount.py out.json

`review-scripts/sets.json` has every set, `review-scripts/results.txt` every summary. The engine needs `cargo build --release` in `review-scripts/rtbridge` first.

- `check_bench.py`: the bench's own loop against `evals.scenarios.run`: 0.41 mm apart at most over 597 samples.
- The plant has no rail and its ball rolls on past the plate; a contact is counted where the rail would be, and distances past 125 mm say only "gone".
- The simulator's ball is not the real one (issue 788), and one ball and one plate were used but for the 48 drawn ones. A count here compares two versions of the law; it is not
  the rate on the machine.
- With the engine the sets are 48 moves: 4 against 1 is a small difference. The light plant said the same (5 of 47 against 1 of 47).
- The light plant (`lite.py`) rolls the ball on an ideal plate. It is for exploring. A flick starts rolling at once there and slides first in the full one, so
  its flick counts are higher, and none of them is used here.
- `uv run --extra dev` fails in this repo ("Extra `dev` is not defined"); the tests ran as `uv run pytest -q`. Seven balance test files: 81 passed.
- No issue was opened; that is left to whoever takes the findings on.
