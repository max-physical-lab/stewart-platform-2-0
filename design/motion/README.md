# Motion study: TOPP-RA and Ruckig against the host's planners

> The study's scripts and outputs (`b1*.py`, `b2_streams.py`, `topp*.py`, `scurve.py`, `smooth.py`, `sequence.py`, `relaxed.py`, `validate_grid.py`, `common.py`, `grid.py`, `out/*.json`) were removed after the verdict; they are at `fc0db695` (`git show fc0db695:design/motion/<file>`).

Verdict (2026-11-29): **no time-optimal planner or Ruckig smoothing is adopted.** The host keeps min-jerk (`host/rules/plan.py`) for
moves and the second-order `StreamFilter` (`host/rules/setpoint.py`, kernel `host/rules/setpoint_kernel.py`) for streams. Nothing here is
imported by the host. The time bar (median time gain ≥ 20 % over min-jerk) is not met by any candidate that passes the
gearbox and torque-share criteria.

## 1. Literature and tools

- **TOPP-RA**: Pham & Pham, IEEE Trans. Robotics 34(3), 2018 ([arXiv 1707.07239](https://arxiv.org/pdf/1707.07239)). Second
  order: bounds acceleration and torque, not jerk.
- **toppra** 0.6.3 (`uv run --with toppra`): constraints `a·s̈ + b·ṡ² + c = v` with a fixed limit per grid point. A speed-dependent
  bound (the drive's power ceiling, the chatter term) is not expressible directly.
- **Ruckig**: Berscheid & Kröger, RSS 2021 ([arXiv 2105.04830](https://arxiv.org/pdf/2105.04830); [ms-iot/ruckig](https://github.com/ms-iot/ruckig)).
  Online, jerk-limited, retargets mid-motion. No plant model and no servo lag.
- **MoveIt / Drake**: not checked.

## 2. Setup

- Model: `host/rules/dynamics.py` `Dynamics` on the built `stewart.xml`; budget `host/rules/plan.py` `budget(dyn, 800 Hz)`: per-leg motor
  acceleration `per_torque·|τ| + chatter·|q̇| ≤ min(a_max, p_max/(N|q̇|))`; crank speed cap `w_max` = 16.36 rad/s (2500 RPM / 16).
- Spread: `common.py` reads the stored delivery spread (0.00263 s, `host/session/delivery.py`) without re-measuring; every result carries
  `stale_spread: true`.
- Motions: 12 roundtrips = 24 legs (home → edge → home) at 85 % of reach (z +120/−19, roll ±33, pitch ±38, yaw ±57, x ±62,
  y +68/−54). 14-waypoint sequence: home, [tilt, tilt + 15 mm along the plate normal, home] × 4 (roll +20, pitch +20, roll −20,
  pitch −20), home.
- Sampling 1 ms; poses → crank by IK; torque from the model at each sample (`common.sample_metrics`).

## 3. Baseline: min-jerk (`out/b1_minjerk.json`)

| motion | duration (s) | torque share (max) | peak crank (rad/s) | peak jerk (rad/s³) | 10–20 Hz jerk band |
|---|---|---|---|---|---|
| 24 legs, median | 0.290 | 1.000 | 4.13–4.28 | 544–24 258 | 29–7 925 |
| 14-waypoint sequence (stops) | 1.464 | 1.000 | 4.12 | 25 778 | 2 128 |

The min-jerk planner runs every leg at the budget's torque share (0.99–1.00), so its time is budget-bound. Its crank speed peaks
near 4.2 rad/s, where the chatter term takes the drive ceiling (`v* = min(a_max/chatter, √(p_max/(N·chatter))) = 4.455 rad/s`).

## 4. Method corrections (relaxed.py; `validate_grid.py` tests them)

- **Scale.** toppra's seidel solve is ill-conditioned on the torque equation: feasibility depends on the scale. `solve_scaled`
  takes the first of (1, 1e4, 1e5, 1e3, 1e2) that passes its check.
- **Check per interval.** The central difference of ṡ² hides a switch at a grid point. `interval_torque` checks both ends of every
  interval with that interval's acceleration.
- **Cap tightening.** toppra enforces grid points only. When the interval peak exceeds the cap, the torque cap is tightened by the
  measured overshoot and re-solved (≤ 8 times). Accepted profiles are feasible on the intervals to 0.1 %.
- **z −19.** Not a formulation error: the scale sensitivity above, plus grid discretisation. min-jerk satisfies every grid
  constraint on z −19 at speed 1 and 250 (`validate_grid.py`, zero violations).

## 5. Relaxed time-optimal bound (`out/relaxed_bound.json`, `out/topp_share.json`)

Relaxed = torque cap a_max/per_torque, no power ceiling, no chatter. 12 roundtrips = 24 legs, all solved.

| regime | median time gain (vs min-jerk) | budget torque share, max over 24 legs | legs over budget |
|---|---|---|---|
| speed 1 (16.36 rad/s) | 18.6 % | 16.04 | 24 of 24 |
| 250 deg/s | 44.5 % | 1.83 | 24 of 24 |
| 60 deg/s | 46.9 % | 1.000 (median 0.80) | 0 of 24 |

The relaxed model drops the power ceiling p_max/(N|q̇|), so at speed 1 and 250 its profiles run the torque cap where the drive cannot
deliver it. Only 60 deg/s is admissible, and there the profile saturates the budget.

**14-waypoint sequence** (relaxed caps; `out/sequence_bound.json`), one-way stops: min-jerk 0.596 / 1.356 / 5.651 s; TOPP-RA with
stops 0.485 / 0.814 / 3.070 s (−18.7 / −40.0 / −45.7 %). The blended TOPP-RA path is a different path (the cubic spline through the
waypoints is 38 % longer and overshoots about 3 mm in z); a fair blended test needs corner rounding at the joins (open item 3).

**Jerk and gearbox excitation** (band = 10–20 Hz RMS of joint jerk, worst leg):
- min-jerk, 60 deg/s: median T 1.18 s, peak jerk 29 rad/s³, band 0.46.
- TOPP-RA, 60 deg/s: median T 0.62 s (−47 %), peak jerk 1.7e5 (×5900), band 1 888 (×4000).
- TOPP-RA, 250 deg/s: peak jerk 2.8–4.0e5 against a min-jerk median of 2.0e3; band 6.8–8.0e3 against 99.

A time-optimal profile is bang-bang in acceleration: every switch is a torque step, which the 10–20 Hz gearbox band sees directly.

## 6. S-curve candidate (`out/scurve.json`)

Ruckig 1 DoF on s: ṡ_max = min over the path of cap/max|q′|; s̈_max = min over the path of (τ_cap − max|g, b ṡ_max² + g|)/|a|
(conservative); s⃛_max = s̈_max/t_j. t_j is a free choice: this formulation has no torque-rate bound. Swept 0.02–1.0 s; zero velocity
and torque violations on the grid at every t_j.

| cap | t_j (s) | median ΔT vs min-jerk | peak jerk × | band × | legs with band ≤ min-jerk | torque share, max |
|---|---|---|---|---|---|---|
| 60 | 0.02 | −41 % | 1094 | 928 | 0 of 24 | 0.46 |
| 60 | 0.1 | −39 % | 219 | 1075 | 0 of 24 | 0.33 |
| 60 | 1.0 | −33 % | 22 | 193 | 0 of 24 | 0.30 |
| 250 | 0.05 | −24 % | 6.5 | 40 | 2 of 24 | 1.08 |
| 250 | 0.3 | +2 % | 1.2 | 5.4 | 2 of 24 | 1.03 |
| 250 | 1.0 | +28 % | 0.39 | 0.85 | 18 of 24 | 1.01 |

No t_j is both no slower and no more exciting than min-jerk.

## 7. Ruckig smoothing of the TOPP-RA reference (`out/smooth.json`)

MoveIt pattern: one jerk-limited Ruckig segment per 10 ms waypoint, 6 DoF; limits 4× the reference peaks. At 1.5× Ruckig refuses the
reference as "inevitably undercut". Duration 1.9–6.4× the TOPP-RA profile; crank speed 1.08–1.50× the cap; tracking error up to
1.16 rad; torque share up to 26 at speed 1; peak jerk ~5× below TOPP-RA, still ~25× min-jerk at 250. Not viable.

## 8. Stream: Ruckig against the setpoint filter (`out/b2_streams.json`)

800 Hz, 4 s, the `StreamFilter` kernel run offline on one `StreamBudget`; Ruckig 6 DoF in pose space. Ruckig fixed = uniform
workspace bounds (v 18.3, a 3856, j 77 127; row-sum, conservative). Ruckig adaptive = the same row-sum bounds at the current pose from
`budget.at`, refreshed every 6 ticks. Brownian: σ 0.05 mm|° per tick, an assumption (Balance's real rate is not measured).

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

Latency per tick: filter median 1.3–6 µs (p99 310–370 µs, the budget refresh every 8 ms); Ruckig fixed median 0.17 µs; Ruckig adaptive
median 2.7–6.8 µs. Adaptive Ruckig clamps 500–1372 ticks; its row-sum bounds are conservative, so a clamp is not a crank violation.
Reading: the filter holds the crank bound except on reversal, where it passes W by 0.4 %; fixed Ruckig is safe but 3.6× slower to
target; adaptive Ruckig is still 1.8× slower. Band excitation is higher for Ruckig on step and reversal, and higher for the filter on
Brownian (×11). The filter's jerk spikes (5e4–7e4) occur at the stream's kinks; the cause is not isolated.

## 9. Verdict against the time bar

| tool | time bar (≥ 20 % median) | budget torque share (≤ 1) | gearbox / tracking | result |
|---|---|---|---|---|
| TOPP-RA, relaxed, 60 deg/s | −47 % ✓ | 1.000 ✓ (saturated) | jerk ×5900, band ×4000 ✗ | **fails** |
| TOPP-RA, relaxed, 250 deg/s | −44.5 % ✓ | 1.83 ✗ | band ×70 ✗ | **fails** |
| TOPP-RA, relaxed, speed 1 | −18.6 % ✗ | 16 ✗ | — | **fails** |
| S-curve (Ruckig 1-DoF on s), 60 deg/s | −33…−41 % ✓ | 0.30–0.46 ✓ | band ×190–1075 ✗ at every t_j | **fails** |
| Ruckig smoothing of TOPP-RA | 2–6× slower ✗ | speed 1.08–1.50× cap ✗ | tracking to 1.16 rad ✗ | **fails** |
| Ruckig vs stream filter | 0.55 s vs 0.30 s to target (adaptive vs filter) ✗ | filter 1.004 at reversal (0.4 %) | Ruckig band ×0.2 of the filter on step, ×11 on Brownian | **filter kept** |

The gearbox criterion decides: every time-optimal profile tested excites the band more than min-jerk.

**Open items** (not done; each needs its own measurement):
1. Power ceiling in the TOPP-RA formulation: at 250 deg/s and speed 1 the relaxed profiles exceed the budget 1.8× and 16×. A
   speed-dependent torque cap (ṡ-indexed, fixed point) is not converged; the 20 % cut is admissible only once it is.
2. Torque-rate (dτ/dt) bound inside the path problem: every time-optimal profile fails the gearbox band criterion (§5). A t_j-scaled
   Ruckig S-curve is a free parameter, not a torque-rate bound.
3. Corner rounding at the waypoint joins, then the blended test (§5 sequence).
4. Balance's real setpoint rate: the Brownian stream's σ (0.05 mm/tick) is an assumption.
5. Re-measure the delivery spread on the real plant (`host/session/delivery.py`); `common.py` still uses the stored value.

**Recommended shape if a time-optimal planner is revisited:** keep min-jerk for plan_move / plan_path. A time-optimal option needs a
torque-rate bound inside the path problem and the drive's power ceiling as a speed-dependent torque cap before a 20 % cut is
admissible at ≥ 250 deg/s; at 60 deg/s the relaxed profile is inside the budget but its jerk excludes it. Streaming keeps
`StreamFilter`; a brake on sign change would close the reversal's 0.4 % over W. Path helpers (`path_terms`, `solve_scaled`,
`s_limits`, `ruckig_s`) use only q(s), q′, q″ and the torque terms, so they take any path and any limits.

## Files

- `common.py`: model, budget, motion sets, metrics (the stored-spread patch is here).
- `b1_minjerk.py` → `out/b1_minjerk.json`: the baseline.
- `topp.py`, `grid.py`, `b1.py`, `b1_grid.py`: the TOPP-RA and grid attempts (did not converge; kept to reproduce the failure).
- `relaxed.py` → `out/relaxed_bound.json`: relaxed TOPP-RA vs min-jerk; `solve_scaled`, `interval_torque`, `path_terms`.
- `sequence.py` → `out/sequence_bound.json`: the 14-waypoint sequence, stops and blended.
- `validate_grid.py`: min-jerk on the grid and two pytest tests (`pytest -q`).
- `topp_share.py` → `out/topp_share.json`: the budget share of every relaxed TOPP profile.
- `scurve.py` → `out/scurve.json`: the S-curve candidate (Ruckig 1-DoF on s), t_j swept.
- `smooth.py` → `out/smooth.json`: TOPP-RA then Ruckig tracking.
- `b2_streams.py` → `out/b2_streams.json`: the stream filter vs Ruckig on four streams.
