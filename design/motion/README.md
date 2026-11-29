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

### TOPP-RA: why it is not measured

- toppra's convex solver takes torque and velocity constraints of the form `a·s̈ + b·ṡ² + c ∈ [−lim, lim]` with a fixed `lim` per
  grid point. The budget's ceiling `p_max/(N|q̇|)` and the chatter term `chatter·|q̇|` depend on the speed itself, so the
  `lim` depends on the solution. Fixing it from the previous pass (`topp.py`) gave a 15× budget overshoot (first pass) or no
  feasible pass (later passes): the fixed point did not converge.
- `grid.py` (forward/backward minimum with the budget checked per grid point, bisection on the step's acceleration interval
  at both ends, and a repair loop lowering the speed cap where the budget is over) did not converge either: the repair loop
  returned no profile on the straight leg.
- So TOPP-RA's time-optimal result on this budget is unavailable. Decision 4's 20 % median cut cannot be tested, and the
  torque-share, speed and jerk columns for TOPP-RA are empty.

## 4. B2 (streambudget vs Ruckig): code reading, no replay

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

| tool | bar | status |
|---|---|---|
| TOPP-RA vs plan_move | median time −20 % at the budget's torque share, not worse in tracking or gearbox excitation | **not assessed**: the budget's speed dependence is outside toppra's convex form; the grid variant did not converge |
| Ruckig vs streambudget | bound adherence, latency and jerk not worse than the self-written part | **not assessed**: B2 not run (§4) |

Neither tool is adopted or rejected on these numbers. The plant tracking-error column stays **pending stamp**.

## 6. Open items

1. Fix the speed-dependent budget in the formulation: a path-speed-indexed (ṡ) grid method that accepts exact per-point
   constraints and converges, or an explicit conservative bound with its time cost measured. Then rerun §3.
2. Confirm the 24-roundtrip enumeration (§2).
3. B2 replay on the stream filter: representative targets from existing logs or `host.record`; compare bound adherence, latency
   and jerk with Ruckig's limits set from `StreamBudget`.
4. MoveIt and Drake sources (§1) and TOPP-RA + jerk smoothing.
5. Re-measure the delivery spread after the stamp (`host/delivery.py`), then rerun everything: the stored spread is stale.

## Files

- `common.py`: model, budget, motion sets, metrics (the stored-spread patch is here).
- `b1_minjerk.py` + `out/b1_minjerk.json`: the baseline (felix run).
- `topp.py`, `grid.py`, `b1.py`, `b1_grid.py`: the TOPP-RA and grid attempts (§3, not converged; kept so the failure can be reproduced).

## 7. Verdict table (relaxed bound, scaled solve; 2026-11-29)

Supersedes §3's TOPP-RA status. The unscaled toppra solve (seidel) is ill-conditioned on this equation (a ~ 1e-3, c ~ 0.3):
feasibility is not monotone in the torque limit, so feasible legs came back "infeasible" and returned profiles were slow. Scaling the
whole torque equation by 1000 fixes it; `validate_grid.py` checks the scaled profile on the grid (torque within 0.1 % of the cap).
plan_move's own min-jerk profile satisfies every grid constraint (validation on roll +33 and y −54: zero violations).

Relaxed model: torque cap a_max/per_torque (no power, no chatter), crank speed cap per regime. Gain = 1 − T_topp/T_minjerk, both
under the same relaxed caps (min-jerk by bisection). Roundtrip = out + back. Source: `out/relaxed_bound.json`.

| regime | median gain, 12 roundtrips | valid | bar (≥ 20 %) |
|---|---|---|---|
| speed 1 (rpm cap, 16.36 rad/s) | 18.5 % | 11 of 12 | **misses** |
| vmax 250 deg/s | 44.5 % | 11 of 12 | passes |
| vmax 60 deg/s | 46.9 % | 12 of 12 | passes |

Legs with no TOPP-RA solution (n/a): z−19 at speed 1 and 250 deg/s; the others all solve. The gains are an **upper bound** (relaxed
model), so the bound passes only where the bar is cleared with margin: the two vmax regimes.

14-waypoint sequence (`out/sequence_bound.json`, relaxed caps):

| regime | min-jerk with stops (s) | TOPP-RA with stops (s) | gain, stops | TOPP-RA blended (s) |
|---|---|---|---|---|
| speed 1 | 0.596 | 0.484 | 18.7 % | 0.771 |
| 250 deg/s | 1.356 | 0.814 | 40.0 % | 2.189 |
| 60 deg/s | 5.651 | 3.070 | 45.7 % | 9.100 |

Blended is slower than stops (−29 % to −61 %). Not a solver contradiction: the blended path is a cubic spline through the waypoints,
38 % longer than the straight segments (metric: 187.8 vs 136.0) and it overshoots the waypoint box by about 3 mm in z. The blended
problem is a different path. A fair blended test needs the same geometry at the joins (corner rounding), not built yet.

Status of the coordinator's steps:
- tangent-exact formulation: not started (the bound passes only at the vmax caps, which are where M3 applies).
- jerk (TOPP-RA's s̈ jumps), gearbox-spectrum measure, Ruckig smoothing: not started.
- B2 on synthetic streams: not started.
- Open: z−19 infeasible at speed 1 and 250 deg/s (not diagnosed; the validation was on roll +33 and y −54).
