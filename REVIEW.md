# Review of the balance's host side

Reviewed: `fix-tubelag` at d3cb71e, the Python that feeds the path. The known fault (the 5 % share in `plan()`, issue 1911) is taken out **in the
bench only**: "fair" gives both axes 1/√2 of every limit; "line" is the straight one-dimensional way that issue 1911 names as its fix. No product
file is changed on this branch.

A **contact** is the ball's centre 125 mm or more from the middle, read from the simulator's truth. A **move**: target out by 40, 60, 80 or 100 mm,
back after 1.2 s, one every 5 s, directions a golden angle apart, the bench's tennis ball. "Full" is the repo's simulator, "light" a quicker
stand-in (last section). Neither has the daemon in it unless the text says so.

**DRAFT: long runs are still going; what is marked (running) has no number yet.**

## Counts (full)

| 200 moves each, "fair" way | contacts | lost |
|---|---|---|
| target out and back | **0 of 200** | 0 |
| the same, 1 of 5 camera frames missing | **0 of 200** | 0 |
| the same, and a push of 150 mm/s at a random moment and direction in the first 2 s | **28 of 190** | 24 |

Ten of the 200 pushed moves are left out: the ball had not come back to the middle after the loss before. Overshoot of the clean pattern, p50 / p90 /
max: out 1.4 / 1.7 / 2.1 mm, back 1.7 / 2.0 / 2.3 mm.

Of the 28: 20 while the ball walks a way planned at the return whose own path peaks 127–413 mm from the middle; 8 with the ball near the 100 mm
target, where the push alone takes it over the 25 mm that are left (7 on the way out, 1 just after the return).

## High

### 1. A way is planned from a tilt it cannot take off in time, and nothing looks at where it goes

`control/balancer.py:240` `_way` (starts from `self.a + est["bias"]`), `control/pointplan.py:37` `plan` (no check of where the way goes).

With both axes given their full share the way still leaves the plate, because it may shed the acceleration it starts with only at 0.4 of the tilt rate
(1880 mm/s³). From the middle at rest with 800 mm/s² (7° of tilt) the fair way peaks at 193 mm, with 1000 at 378 mm (`wayreach.py`). The straight
way of issue 1911 has the same fault along its line: starting 60 mm out with 1000 mm/s² toward the target, it runs 129 mm past the middle.
The law follows the way, not the target, so the ball goes there.

- Case: seed 2, move 18 (80 mm, push at 0.87 s). At the return the plate gives 1047 mm/s²; the way planned there peaks at 261 mm; contact 0.69 s later.
- One part changed: (running) the same runs again with no way, with a way refused when it strays, and with each other part changed.

### 2. The daemon follows the law 35–40 ms late; the simulator has no daemon, and the law is not told

`rtcore/crates/sp2-core/src/engine/modes.rs:437` `v_env`; `rtcore/crates/sp2-core/src/tag_grid.rs:47` `filter_spacing_window`;
`host/session/simtrial.py` (no daemon); `host/machine/balllag.py:26` (the law is told 5.4 ms, the drives alone).

The daemon's filter takes every new target as a place to stop, so while the tilt moves at v it stays v²/2a behind. `a` is what is left of the crank
budget when a stop has to hold for ticks of 0.62 to 25 ms: 350–750 deg/s². At 51.5 deg/s and 626 deg/s² that is 2.1°; the trace shows 2.2°.
This is inside the certified cone with 0 tube exits: it is not the fault this branch fixes, it is what is left after it.

| engine, targets at 114 Hz (`enginelag.py`, `engineparts.sh`) | late by |
|---|---|
| as on this branch | 40 ms |
| stop planned for a steady tick | 30 ms |
| that, and the law's own crank budget (4900 deg/s²) with 1800 deg/s² an axis | 22.5 ms |
| the filter alone, no stop rule | 17.5 ms |

What it costs (light, line way that must not stray 10 mm, push of 150 mm/s): 1 contact of 47 without the engine, 5 of 47 with it. The clean pattern
stays at 0 of 48 with it. This is a finding for whoever owns the daemon: the changed numbers above are a measurement, not a proposal; the window is
there so that a late tick can still stop.

## Medium

### 3. A target set again while a ball is still braking plans a way off the plate

`control/balancer.py:221` `set_target` makes a new way due even for the same point. Light, a flick of 200 or 300 mm/s from the middle, the target set to
the middle again 0.05, 0.2 or 0.4 s later, 3 moves each: 2, 0, 2 and 3, 3, 3 contacts; left alone 0 of 3 and 0 of 3. (running: full, 12 each)

### 4. At the edge it is the way, not the bias, that holds the ball

`control/balancer.py:283` drops the way only when the ball is lost. (running: full numbers)

### 5. The bias winds up against anything that holds the ball, and throws it when it is let go

`control/estimator.py` BallKF, `control/balancer.py` `_want` (`- b`). A ball held still reads as a bias equal and opposite to the tilt: 63 % of it in
0.12 s. The law then asks for more tilt. Light, held 1 s at 60 or 100 mm and let go: over the opposite edge 3 of 3; with the law reading no bias
0 of 3 (back in 0.43 s). (running: full numbers)

## Low

- `control/balancer.py:283`: a ball unseen for 0.6 s from 0.35 s after the move's start: 3 contacts of 48 (light); no way 0, line way 0. Levelling twice as
  fast makes it worse (6 of 48).
- `control/balancer.py:215` `set_reference` leaves a way being walked in place, and `_want` prefers the way: the path is never followed (10 s later the law
  still stands at the way's end). No caller in the host does this today.

## Looked at, no fault found

Contacts on the light plant, 48 moves each: frames twice 0; 1 frame in 5 20 ms late 0; ball unseen 0.2 s or 0.45 s 0; level error (1.5, −1)° 0.
The estimator with 1 of 5 frames missing: rms 0.48 mm / 7.4 mm/s against 0.44 / 7.0 (`filterprobe.py`).

## Which test should have caught it

(being finished) No test sets a target while the plate still tilts, and none counts the edge. `evals/steps.py` and `evals/randomballs.py` hold each
point 3–4 s; `evals/scenarios.py:59-72` has pushes without a new target and a new target without a push; `tests/test_pointplan.py:23-45` checks the
way's bounds and its end, never where it goes, and with a jerk of 9000 where the law uses 1880.

## How to run it again, and what the numbers cannot say

(being finished) `uv run --extra dev` fails here ("Extra `dev` is not defined"); the tests ran as `uv run pytest -q`.
