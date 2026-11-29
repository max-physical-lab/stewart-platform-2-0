# Motion study: TOPP-RA and Ruckig against the host's planners (docs/unify-plan/16 M5)

Status: **the decision-4 bar is not assessed.** The baseline (min-jerk, `host/plan.py`) is measured. TOPP-RA could not be run
on the budget (§3), and the stream comparison with Ruckig (B2) is not run. Nothing here changes `host/`; the study code is in
`design/motion/`. Research code: none of it is imported by the host.

## 1. Literature and tools checked

- **TOPP-RA**: Pham & Pham, "A New Approach to Time-Optimal Path Parameterization Based on Reachability Analysis", IEEE
  Trans. Robotics 34(3), 2018 ([arXiv 1707.07239](https://arxiv.org/pdf/1707.07239)). Two passes over a path grid, controllable
  sets from the end state, then a greedy forward pass; O(mN) in constraints m and grid N. It is second order: it bounds
  accelerations and torques, not jerk, so jerk must be measured. Follow-ups: Spasojevic et al. (asymptotic optimality), Fan
  et al. (Cartesian paths with joint jerk limits).
- **toppra** library 0.6.3 (`uv run --with toppra`): canonical linear constraints `a·s̈ + b·ṡ² + c = v`, `Fv ≤ g` with per-grid
  coefficients. Velocity and torque constraints are supported; a speed-dependent bound is not expressible (§3).
- **Ruckig**: Berscheid & Kröger, "Jerk-limited Real-time Trajectory Generation with Arbitrary Target States", RSS 2021
  ([arXiv 2105.04830](https://arxiv.org/pdf/2105.04830); [ms-iot/ruckig](https://github.com/ms-iot/ruckig)). Online, jerk-limited,
  multi-DOF synchronised, arbitrary target state, retargets mid-motion. No plant model and no servo lag: it assumes the
  commanded trajectory is followed.
- **MoveIt / Drake**: not checked in this pass (no source read). The brief asks for it; it stays open.
- **TOPP-RA + jerk smoothing**: not checked in this pass; the decision-4 note (time from TOPP-RA, smoothing from Ruckig) is open.

## 2. Setup

- Model: `host/dynamics.py` `Dynamics` on the built `stewart.xml`, budget `host/plan.py` `budget(dyn, 800 Hz)`: per-leg motor
  acceleration `per_torque·|τ| + chatter·|q̇| ≤ min(a_max, p_max/(N|q̇|))`; crank speed cap `w_max` = 16.36 rad/s (2500 RPM / 16).
- **Stale spread (pre-stamp)**: `host/delivery.py` refuses its stored measurement (stale timing model), and re-measuring needs the
  plant, which is blocked until the stamp. `common.py` reads the stored spread (0.00263 s) without the refusal; every result
  carries `stale_spread: true`.
- Motions: 12 roundtrips = 24 legs (home → edge → home) at the brief's 85 %-of-reach edges (z+120/−19, roll ±33, pitch ±38,
  yaw ±57, x ±62, y +68/−54). The brief says "24 roundtrips" for those 12 edges; the enumeration used is 12 × 2 legs, which the
  brief should confirm. The 14-waypoint sequence: home, [tilt, tilt + 15 mm along the plate normal, home] × 4 (roll +20, pitch
  +20, roll −20, pitch −20), and home.
- Sampling 1 ms; poses → crank by IK; torque from the model at each sample (`common.sample_metrics`).

## 3. B1 result (min-jerk baseline, `out/b1_minjerk.json`)

| motion | duration (s) | torque share (max) | peak crank (rad/s) | peak jerk (rad/s³) | 10–20 Hz jerk band |
|---|---|---|---|---|---|
| 24 legs, median | 0.290 | 1.000 (worst 1.000) | 4.13–4.28 | 544–24 258 | 29–7 925 |
| 14-waypoint sequence (stops) | 1.464 | 1.000 | 4.12 | 25 778 | 2 128 |

Reading: the min-jerk planner runs every leg at the budget's torque share (0.99–1.00), so its time is budget-bound. Its
crank speed peaks near 4.2 rad/s, where the chatter term takes the drive ceiling: the speed at which the budget closes is
`v* = min(a_max/chatter, √(p_max/(N·chatter))) = 4.455 rad/s` (the `cap` in §4). Jerk is large on short legs (z−19: 24 000
rad/s³), as min-jerk's peak acceleration grows with 1/T².

### TOPP-RA: why it is not measured (superseded: §7 measures it on the relaxed model)

- toppra's convex solver takes torque and velocity constraints of the form `a·s̈ + b·ṡ² + c ∈ [−lim, lim]` with a fixed `lim` per
  grid point. The budget's ceiling `p_max/(N|q̇|)` and the chatter term `chatter·|q̇|` depend on the speed itself, so the
  `lim` depends on the solution. Fixing it from the previous pass (`topp.py`) gave a 15× budget overshoot (first pass) or no
  feasible pass (later passes): the fixed point did not converge.
- `grid.py` (forward/backward minimum with the budget checked per grid point, bisection on the step's acceleration interval
  at both ends, and a repair loop lowering the speed cap where the budget is over) did not converge either: the repair loop
  returned no profile on the straight leg.
- So TOPP-RA's time-optimal result on this budget is unavailable. Decision 4's 20 % median cut cannot be tested, and the
  torque-share, speed and jerk columns for TOPP-RA are empty.

## 4. B2 (streambudget vs Ruckig): code reading (replayed in §7)

- `host/streambudget.py` `StreamBudget` derives the budget (W, C, per-pose acceleration room with the servo's catch-up, the
  gravity refusal). It produces limits. Ruckig does not replace it: Ruckig would take `W` and the room as its limits.
- `host/setpoint.py` `StreamFilter` and `host/setpoint_kernel.py` `step` do the shaping: a critically damped second-order pull
  toward the target, the acceleration scaled to the room at the catch-up peak (`_peak`, `_cap`), the velocity scaled to `W`
  (`_fit`), and the brake (`over > 1`). **That step is what Ruckig would replace**, and only that step.
- Caller: `host/motion.py` (the stream path) and `tests/test_host_motion.py`.
- What Ruckig does not do: it has no servo lag, so the room would have to be the catch-up peak (the 1.25–1.41× overshoot of
  `catch_up`); its jerk limit would be a new free parameter; and it cannot express the coupling of legs through `Jr` that
  `catch_up` models. A replay (bound adherence, latency to target, jerk) is the next step. Not run.

## 5. Verdict against decision 4 (16-motion-control.md §1.4)

Final per tool in §7 (the 2026-11-29 results). Neither TOPP-RA nor the S-curve nor Ruckig smoothing is adopted; the streaming
filter stays. The plant tracking-error column stays **pending stamp**.

## 6. Open items

1. Power ceiling in the TOPP-RA formulation (§7): at 250 deg/s and speed 1 the relaxed profiles exceed the budget 1.8× and 16×. A
   speed-dependent torque cap (ṡ-indexed, fixed point) is not converged; the 20 % cut is admissible only once it is.
2. Torque-rate (dτ/dt) bound inside the path problem: the gearbox band criterion (§7) is what every time-optimal profile fails. A
   t_j-scaled Ruckig S-curve is a free parameter, not a torque-rate bound.
3. Corner rounding at the waypoint joins, then the blended test (§7 sequence; left for M6).
4. Balance's real setpoint rate: the Brownian stream's σ (0.05 mm/tick) is an assumption, not measured.
5. Re-measure the delivery spread after the stamp (`host/delivery.py`), then rerun everything: the stored spread is stale.

## Files

- `common.py`: model, budget, motion sets, metrics (the stored-spread patch is here).
- `b1_minjerk.py` + `out/b1_minjerk.json`: the baseline (felix run).
- `topp.py`, `grid.py`, `b1.py`, `b1_grid.py`: the TOPP-RA and grid attempts (§3, not converged; kept so the failure can be reproduced).
- `relaxed.py` (+ `out/relaxed_bound.json`): the relaxed TOPP-RA vs min-jerk bound; `solve_scaled` (scale search + interval check
  + cap tightening), `interval_torque`, `path_terms` (the general path interface, reused below).
- `sequence.py` (+ `out/sequence_bound.json`): the 14-waypoint sequence, stops and blended.
- `validate_grid.py`: min-jerk on the grid (zero violations at speed 1 and 250) and two pytest tests (`pytest -q`).
- `topp_share.py` (+ `out/topp_share.json`): the budget share of every relaxed TOPP profile.
- `scurve.py` (+ `out/scurve.json`): the S-curve candidate (Ruckig 1-DoF on s), t_j swept.
- `smooth.py` (+ `out/smooth.json`): TOPP-RA then Ruckig tracking (MoveIt pattern).
- `b2_streams.py` (+ `out/b2_streams.json`): the stream filter vs Ruckig (fixed and budget-adaptive bounds) on four streams.

## 7. Results and verdict (2026-11-29; supersedes §3 and §5)

Method corrections (relaxed.py; `validate_grid.py` tests them):
- **Scale.** toppra's seidel solve is ill-conditioned on the torque equation: feasibility depends on the scale (z−19 infeasible at
  1000, feasible at 1 and 1e4; roll+33 the reverse). `solve_scaled` takes the first of (1, 1e4, 1e5, 1e3, 1e2) that passes its check.
- **Check per interval.** The central difference of ṡ² averages the two intervals at a grid point and hides a switch: the blended
  spline read 1.20·cap that way. `interval_torque` checks both ends of every interval with that interval's acceleration.
- **Cap tightening.** toppra enforces its grid points only. When the interval peak exceeds the cap, the torque cap is tightened by
  the measured overshoot and re-solved (≤ 8 times). Accepted profiles are feasible on the intervals to 0.1 %; T is slightly slower
  than the untightened solve, and that is the honest bound.
- **z−19 cause.** Not a formulation error: the scale sensitivity above, plus grid discretization. plan_move's min-jerk profile
  satisfies every grid constraint on z−19 at speed 1 and 250 (validate_grid, zero violations).

**Relaxed bound** (torque cap a_max/per_torque, no power, no chatter; 12 roundtrips = 24 legs, all solved; `out/relaxed_bound.json`,
`out/topp_share.json`):

| regime | median time gain (vs min-jerk) | budget torque share, max over 24 legs | legs over budget |
|---|---|---|---|
| speed 1 (16.36 rad/s) | 18.6 % | 16.04 | 24 of 24 |
| 250 deg/s | 44.5 % | 1.83 | 24 of 24 |
| 60 deg/s | 46.9 % | 1.000 (median 0.80) | 0 of 24 |

The relaxed model drops the power ceiling p_max/(N|q̇|), so at speed 1 and 250 its profiles run the torque cap at speeds where the
drive cannot deliver it. Only 60 deg/s is admissible, and there the profile saturates the budget.

**14-waypoint sequence** (relaxed caps; `out/sequence_bound.json`), one-way stops: min-jerk 0.596 / 1.356 / 5.651 s; TOPP-RA with stops
0.485 / 0.814 / 3.070 s (−18.7 / −40.0 / −45.7 %); TOPP-RA blended 0.880 / 2.199 / 9.100 s (+48 / +62 / +61 % against min-jerk with
stops). The blended path is a different path, not a solver result: the cubic spline through the waypoints is 38 % longer (metric
187.8 vs 136.0) and overshoots about 3 mm in z. A fair blended test needs corner rounding at the joins: **left for M6**.

**Jerk and gearbox excitation** (sample_metrics; band = 10–20 Hz RMS of joint jerk, worst leg):
- min-jerk, 60 deg/s: median T 1.18 s, peak jerk 29 rad/s³, band 0.46.
- TOPP-RA, 60 deg/s: median T 0.62 s (−47 %), peak jerk 1.7e5 (×5900), band 1 888 (×4000).
- TOPP-RA, 250 deg/s: peak jerk 2.8–4.0e5 against a min-jerk median of 2.0e3; band 6.8–8.0e3 against 99.
A time-optimal profile is bang-bang in acceleration: every switch is a torque step, which the 10–20 Hz gearbox band sees directly.

**S-curve candidate** (Ruckig, 1 DoF on s; ṡ_max = min over the path of cap/max|q′|; s̈_max = min over the path of
(τ_cap − max|g, b ṡ_max² + g|)/|a| (conservative); s⃛_max = s̈_max/t_j). t_j is a free choice: this formulation has no torque-rate bound.
Swept 0.02–1.0 s (`out/scurve.json`; 24 legs each; zero velocity and torque violations on the grid at every t_j):

| cap | t_j (s) | median ΔT vs min-jerk | peak jerk × | band × | legs with band ≤ min-jerk | torque share, max |
|---|---|---|---|---|---|---|
| 60 | 0.02 | −41 % | 1094 | 928 | 0 of 24 | 0.46 |
| 60 | 0.1 | −39 % | 219 | 1075 | 0 of 24 | 0.33 |
| 60 | 1.0 | −33 % | 22 | 193 | 0 of 24 | 0.30 |
| 250 | 0.05 | −24 % | 6.5 | 40 | 2 of 24 | 1.08 |
| 250 | 0.3 | +2 % | 1.2 | 5.4 | 2 of 24 | 1.03 |
| 250 | 1.0 | +28 % | 0.39 | 0.85 | 18 of 24 | 1.01 |

No t_j is both no slower and no more exciting than min-jerk.

**Ruckig smoothing of the TOPP-RA reference** (MoveIt pattern: one jerk-limited Ruckig segment per 10 ms waypoint, 6 DoF; limits 4×
the reference peaks; at 1.5× Ruckig refuses the reference as "inevitably undercut"; `out/smooth.json`): duration 1.9–6.4× the TOPP-RA
profile on the same legs; crank speed reaches 1.08–1.50× the cap; tracking error up to 1.16 rad; torque share up to 26 at speed 1;
peak jerk ~5× below TOPP-RA, still ~25× min-jerk at 250. Not viable.

**Stream: Ruckig against the setpoint filter (B2)** (`out/b2_streams.json`; 800 Hz, 4 s, the StreamFilter kernel run offline on one
StreamBudget; Ruckig 6 DoF in pose space; Ruckig fixed = uniform workspace bounds v 18.3, a 3856, j 77 127 (row-sum, conservative);
Ruckig adaptive = the same row-sum bounds at the current pose from budget.at, refreshed every 6 ticks. Brownian: σ 0.05 mm|° per tick,
an assumption, Balance's rate is not in the docs):

| stream | method | speed share (crank ≤ 1) | torque share | time to 0.1 mm (s) | peak jerk (rad/s³) | band | rms error |
|---|---|---|---|---|---|---|---|
| step | filter | 0.97 | 0.56 | 0.30 | 5.4e4 | 248 | 1.02 |
| step | Ruckig fixed | 0.10 | 0.12 | 1.10 | 1.9e3 | 40 | 2.84 |
| step | Ruckig adaptive | 0.20 | 0.17 | 0.55 | 2.4e3 | 72 | 2.04 |
| ramp | filter | 0.45 | 0.28 | — | 593 | 17 | 0.80 |
| ramp | Ruckig fixed | 0.08 | 0.11 | — | 790 | 36 | 3.21 |
| ramp | Ruckig adaptive | 0.17 | 0.15 | — | 1028 | 65 | 1.80 |
| Brownian | filter | 0.15 | 0.14 | — | 1857 | 87 | 0.358 |
| Brownian | Ruckig fixed | 0.32 | 0.24 | — | 4561 | 813 | 0.252 |
| Brownian | Ruckig adaptive | 0.34 | 0.25 | — | 8176 | 971 | 0.239 |
| reversal | filter | **1.004** | 0.64 | — | 7.2e4 | 1164 | 7.23 |
| reversal | Ruckig fixed | 0.08 | 0.11 | — | 755 | 134 | 7.65 |
| reversal | Ruckig adaptive | 0.17 | 0.15 | — | 1008 | 225 | 8.00 |

Latency per tick (wall time): filter median 1.3–6 µs, p99 310–370 µs (the budget refresh, every 8 ms); Ruckig fixed median 0.17 µs;
Ruckig adaptive median 2.7–6.8 µs, p99 ~310 µs (its own budget.at calls). Adaptive Ruckig clamps 500–1372 ticks: its row-sum bounds are
conservative, so a clamp is not a crank violation (the measured speed share stays below 0.35). Reading: the filter holds the crank bound
except on reversal, where it passes W by 0.4 % (the kernel's documented reversal case); fixed Ruckig is safe but 3.6× slower to target;
adaptive Ruckig halves that gap and still is 1.8× slower; band excitation is higher for Ruckig on step and reversal and higher for the
filter on Brownian (×11). The filter's jerk spikes (5e4–7e4) occur at the stream's kinks; the cause is not isolated.

**Verdict against decision 4** (16-motion-control.md §1.4):

| tool | time bar (≥ 20 % median) | budget torque share (≤ 1) | gearbox / tracking | result |
|---|---|---|---|---|
| TOPP-RA, relaxed, 60 deg/s | −47 % ✓ | 1.000 ✓ (saturated) | jerk ×5900, band ×4000 ✗ | **fails** |
| TOPP-RA, relaxed, 250 deg/s | −44.5 % ✓ | 1.83 ✗ | band ×70 ✗ | **fails** |
| TOPP-RA, relaxed, speed 1 | −18.6 % ✗ | 16 ✗ | — | **fails** |
| S-curve (Ruckig 1-DoF on s), 60 deg/s | −33…−41 % ✓ | 0.30–0.46 ✓ | band ×190–1075 ✗ at every t_j | **fails** |
| Ruckig smoothing of TOPP-RA | 2–6× slower ✗ | speed 1.08–1.50× cap ✗ | tracking to 1.16 rad ✗ | **fails** |
| Ruckig vs stream filter (B2) | 0.55 s vs 0.30 s to target (adaptive vs filter) ✗ | filter 1.004 at reversal (0.4 %) | Ruckig band ×0.2 of the filter on step, ×11 on Brownian | **filter kept** |

No time-optimal candidate is adopted: the gearbox criterion decides it, because every time-optimal profile tested excites the band
more than min-jerk. The bound is adequate for the streaming filter's kept role, with the reversal overshoot noted below.

**Recommended M6 shape** (for the coordinator's decision):
1. Planner: keep plan_move / plan_path (min-jerk). It is the only shape that passes the gearbox criterion; its time cost is the gap.
2. Time-optimal option only as a jerk-bounded problem: a torque-rate bound inside the path problem (not a t_j chosen afterwards), plus
   the drive's power ceiling as a speed-dependent torque cap. Both are needed before a 20 % cut is admissible at ≥ 250 deg/s. At
   60 deg/s the relaxed profile is inside the budget but its jerk excludes it.
3. Streaming: keep StreamFilter; add a brake on sign change to close the reversal's 0.4 % over W. No Ruckig replacement.
4. Blending: corner rounding at the waypoint joins before any blended test.
Path generality: `path_terms`, `solve_scaled`, `s_limits`, `ruckig_s` use only q(s), q′, q″ and the torque terms; M6 can call them
with any path and any limits.

Status: branch `motion-study`, not merged. Open items: §6.
