# Bring-up and identification: first power-on to a sim that is refit and validated

> Phase 1 of the project plan ends with the procedures that measure the real machine and refit the sim; phase 3 (RL) must
> never train on an uncalibrated sim. The estimators are the package `ident/`: they read **logs** (`ident/log.py` `Run`:
> what the host sent, what the encoders read, what the camera saw) and so run the same on the simulated machine and on the
> real one. Each was validated against a hidden truth injected into the sim (`tests/test_ident_*.py`); the numbers below are
> those runs. What is ASSUMED until the real machine says is marked **[assumed]**. Hardware choices that are the user's
> (CAN address ↔ leg, camera board orientation) are **[open]** and stay open.

## 0. Rules for every step

| Rule | Why |
|---|---|
| Record everything: `Recorder().attach(host)` (works on `Host` for both machines), `Run.save("<step>.npz")`; the analysis reads files | lessons-from-1.0 E: no thinking from memory, no filtered logs |
| Order matters (below); step 2 runs **twice**: coarse at first power-on (the nominal 20 ms camera latency is enough to hold a ball), final after steps 3–4 | level needs a held ball; servo and latency need a trim |
| Power-down only from home → landing pose (never at tilt) | 1.0 fell 65 mm from pitch 23° |
| Speed: motor ≤ 1500 RPM until step 3 clears it (K8 limit cycle), 0x9D set (129° motor, `host/fwboot.py`) before any F5 stream | servo42d-model §6, §8 |
| First moves are small (±2° crank, 1 s) and the plate is within reach of a hand on the supply | no data yet on back-drive (`simulation.md` placeholder list) |

Output of the whole sequence: `calibration.json` (`ident/calibrate.py` `Cal`: `zero` → `Host.cal`), the leg table, `servo` per leg, camera latency/noise, the ball law; then `ident/suite.py` compares sim and real.

## 1. CAN, leg mapping, direction, homing — structure, not numbers

| | |
|---|---|
| Measured | bus health (TEC/REC = 0), each drive's address, firmware, 0x35 single-turn angle at the landing pose, which leg an address moves and which way +q turns it |
| How | Bus: lessons-from-1.0 A (no-ack `8C 00 00`, **one unanswered request per drive**, 500 kbit/s, G474 three buses × two drives; `controller-g474.md`). Mapping: with the marker camera (§4) on, step **one** drive by +3° crank (others holding, current ≤ 1 A) and read the plate's pose change; `ident/legmap.py` `match` names the leg and sign whose Jacobian column explains it (cos ≥ 0.99, runner-up ≤ 0.8 in the synthetic test; smallest angle between two legs' columns at home is `confusable` ≥ 20°) |
| Safety | ≤ 1 A, ±3°, others held; abort on any drive state ≠ on |
| Sets | the address → leg table and sign (firmware, **not** the sim: the sim's legs are indexed by the CAD) |
| Accept | six steps each name a distinct leg; reverse step gives the opposite sign; 0x35 at the stops reproduces to ± 1° crank on a re-boot |
| **[open]** | The CAN address ↔ leg mapping and the direction convention are the user's call. The detector reports what the plate did; the user confirms it against the wiring and signs it off |
| Homing | A single-turn absolute motor encoder through 1:16 gives the crank only mod 22.5°, so the boot origin comes from the landing pose (`host/machine.py` `calibrate`: 0x35 at the fixture + the crank angles of the fall onto the stops). A fall landing more than 11° of crank from the factory's boots a wrong turn: accept = three power-cycles land the same origin (± 2°). Its residual error is what §2 measures: prior `ident/homing.py` `PRIOR` = 0.03 rad (1.7°) per crank |

## 2. Plate level, tilt and the homing residual (the largest single loss)

**What the sim shows.** A hidden encoder zero error `z` (6 crank offsets) makes the plate stand at `FK(IK(sp) + z)`: 0.5–1 ° of tilt at home and mm-level offsets across the workspace for z ~ N(0, 0.02 rad) (raw residual over 20 test poses: **max 3.1 mm / 1.10°, rms 1.27 mm / 0.43°**). Catch goes from ~65 % to ~95 % when the plate is level; this is the first thing to fix.

**Candidates tried** (sim, hidden z, golf and ping-pong ball, 8 runs):

| Procedure | Result | Verdict |
|---|---|---|
| Balance's KF bias state → tilt | after 8 s the bias is still ramping (−17 → −63 mm/s², `bias_walk`); not converged | too slow; also absorbs ball-model error |
| Contacts (`host/level.py` EKF) | needs throws; ~1 contact per throw; the existing online path | keep for drift during Return; not the bring-up |
| **A ball held at rest by Balance: the mean setpoint of the hold** | true plate tilt ≤ 0.06° at 0.5 s after the release, ≤ 0.026° from 1 s on (8 runs), whatever the zero error (up to 0.76°) | **chosen** |
| Rolling-acceleration regression (ball released at rest on a held tilt) | would give 0.01° statistically in 0.5 s (σ_a ≈ 1 mm/s² vs 12 mm/s² per 0.1°) but its scale needs the ball's k and it needs a re-centre after every pulse | not built: Balance already does the re-centering |

**Procedure** (`ident/level.py`, `ident/calibrate.py`, sim driver `ident/sim.py balance_at`):
1. Move to a base (`calibrate.BASES`: home and six other (x, y, z, yaw), level tilt), place the ball at the centre, Balance for 2.2 s.
2. `level.equilibrium`: the mean setpoint over [1.0, 2.0] s after the release, accepted only if the filter's ball speed rms < 40 mm/s and its position within 15 mm of its mean; sd = √(block scatter² + 0.03°²) — 0.03° is the rolling-friction dead band **[assumed]** (sim: 2e-5 m rolling length / 21 mm ≈ 0.054° as a band; the real ball is measured in §5's drop test: place the ball on a plate tilted by a known 0.05–0.2° and see when it creeps).
3. Each hold is a row "the plate stood level at this setpoint" (`Homing.add_tilt`); `Homing.solve` (Gauss–Newton on the host's own IK/FK) gives `z` and its covariance. `Cal.zero` → `Host.cal`: the host trims by it at rest (`host/host.py _retrim`), the online level EKF adds on top.

**Why several bases.** Tilt rows at one pose fix that pose's tilt only (home tilt error 0.027° but 0.7–3.8 mm and 0.2–0.65° at other poses, 4 draws). The zero error shows as a different tilt at each (x, y, z, yaw), so tilt alone pins all six offsets.

| Holds (golf, z sd 0.02 rad, 4 draws, 20 test poses = 4 × 5) | max pos | max rpy | rms pos | rms rpy |
|---|---|---|---|---|
| none (raw) | 3.15 mm | 1.10° | 1.27 mm | 0.43° |
| 5 bases (`FAST`, ≈ 3 s each, ~15 s of Balance) | 1.10 mm | 0.098° | 0.35 mm | 0.027° |
| 7 bases (`BASES`, ~25 s of Balance) | 0.91 mm | 0.080° | 0.27 mm | 0.022° |

Home's tilt after calibration is ≤ 0.015° in all of these. **Time to the stated residual: the fastest wins are the first 1 s of each hold; the whole sequence is 25–40 s including the moves between bases.** The target ≤ 0.1° residual tilt is met by the first hold alone at the point where it was measured (0.03° from 1 s) and across the workspace by five bases.

**Camera pose rows (optional, to take the mm out).** A marker pattern on the plate (`ident/marker.py`; on the real machine a printed pattern, **[open]** layout) lets the camera give the plate's whole pose in *its* frame (`pose_from_pixels`) = the frame the ball is seen in. `camera.pose_rows` adds 6-row observations; combined with the ball's tilt rows the translation/yaw part of `z` that tilt cannot see is measured directly. Result in the sim (3 seeds, z sd 0.02 rad, 7 bases + marker poses at the holds' setpoints, 0.3 px noise): pos **0.019–0.028 mm, rpy 0.012–0.015°** residual over the test poses, against up to 1.0 mm / 0.19° from tilt rows alone. The ball's tilt rows are then redundant and only guard against a mis-set marker model. **Caveat:** this assumes the camera extrinsics (its pose against the plate frame) are exact; the real camera is placed with a few tenths of a degree/mm of error, which the rows would absorb into `z`. Use marker rows only after the camera's pose has been fixed against the tilt rows (they must agree to 0.1° / 1 mm); a disagreement is the camera calibration error, reported as such, not folded into the trim.

Sim parameter it sets: `SimMachine.zero` (hidden truth) ← none; on the real machine `Host.cal` (the trim) — the sim is already "right"; the residual `cov` becomes the RL domain-randomization range (§7).

## 3. Servo response per joint: td, kp, kv, ceilings, J0

TODO-SERVO

## 4. Camera: latency, noise, intrinsics

| | Latency | Noise | Intrinsics |
|---|---|---|---|
| Measured | exposure → host (s) | marker/ball pixel scatter at rest (px) | focal length, principal point, board orientation, the acrylic |
| How | `ident/latency.py`: plate moved by a 2.3/1.7/1.1 Hz multisine (6° roll, 5° pitch, 4° yaw, ~15 mm/s), markers seen; scan τ so the pixels at arrival match the encoder-driven prediction at arrival − τ (offset per marker removed), parabola through the minimum. 5 s | `ident/camera.py noise_px` on a still plate, 50 frames | pixels vs the encoder-driven prediction at ≥ 10 poses (the same module, extended): f, cx, cy. Not built; the model (`balance/camera.py`) is the rig's pinhole + two acrylic slabs |
| Safety | small amplitudes | none | none |
| Sets | `CameraSpec.latency` | `CameraSpec.noise_px`, `noise_d_px` | `rig.json camera` (`twin/camera.py SPEC`) |
| Accept | sim: **|τ̂ − τ| ≤ 0.03 ms** for τ = 12, 31, 58 ms (frame = 8.3 ms); real: repeat gives ± 0.5 ms | rms within 10 % of the repeat | residual rms ≤ 0.3 px |

Latency sd from the fit is 0.04 ms (467 frames, 0.5 px rms); real USB jitter will dominate: use the spread of 3 repeats, not this sd. **[open]** The camera's image +x vs world +X (board orientation) and 102° diagonal vs horizontal: the intrinsics fit must decide the second (f and the aspect), the first is the user's mounting call and shows up as a 90° rotation of the marker response in `legmap`.

## 5. Ball: restitution e(v_n) and friction

Same fit that made `returning/law.json` (`returning/fit.py`), fed camera arcs instead of plant state (`ident/ball.py fit_law`; the camera cannot see spin, so the ball goes in with none).

| | |
|---|---|
| How | Level, held plate (§2 first). Drops from 2–50 cm (v_n 0.5–3 m/s) at the plate centre and the pitcher's oblique throws (`host/pitch.py`, v_t 0–2 m/s, no spin), ≥ 3 per cell, ~70 throws, one ball type at a time; arcs by `returning/restitution.py _arc`; plate still, so u = 0 |
| Safety | ball off the edge: the plate is held at home; a net |
| Sets | `balance/ball.py` `restitution`, `returning/law.json` (e_v/e_val, λ), the Monte Carlo's e scale κ |
| Accept (synthetic: hidden law, 12 mm/s arc noise, 72 throws) | e at every v_n within 3 %, λ ± 0.15 (`tests/test_ident_ball.py`); μ is **not identifiable** in the strike regime (a strike's tangential impulse sticks in all but a few throws; `law.json` `slid` 1/120): keep the prior |

## 6. Sim-vs-real validation suite

`ident/suite.py`: the same host scripts (`host/scripts.py`: heave, tilt, sway, fast) run on both machines with the marker camera on; per script `script_metrics` gives the crank tracking error (after the fitted delay), the encoders' peak speed, the plate's rms pose error against the setpoint from the markers; `balance_metrics` is `balance/scenarios.py` `metrics` of the same Balance case (`offset`, `flick`, `level`) on both. `compare` applies the tolerance per metric (`suite.TOL`: 15–30 % relative with an absolute floor). Passing = every metric inside its tolerance after steps 1–5 are applied to the sim; a failure points at the step whose parameter that metric is most sensitive to (table in `tests/test_ident_suite.py`).

## 7. Randomization spec for RL: the uncertainty left after calibration

TODO-RANDOM

## 8. Open items for the user

| # | Open | Why it is not decided here |
|---|---|---|
| 1 | CAN address ↔ leg and the sign of +q | Wiring; the detector (`ident/legmap.py`) reports, the user signs off (CLAUDE.md "待使用者決定") |
| 2 | Camera board orientation (4:3 long edge) and 102° diagonal vs horizontal | Mounting is the user's; the intrinsics fit (§4) decides the second |
| 3 | Marker pattern layout for pose rows (§2) | A printed pattern; 5 points over ≥ 60 mm with a non-symmetric arrangement works in the sim |
| 4 | The real rolling dead band (`level.FLOOR`, 0.03° assumed) | Needs the ball on the real plate: a tilt ladder of 0.05–0.2° |
| 5 | The camera's principal point and extrinsics into `balance/camera.py` | Fitted in §4, applied by the user once seen |
| 6 | Real values for: back-drive, friction, belt compliance, plate mass | No hardware data; placeholders in `simulation.md` stay randomized (§7) |
| 7 | Task workspace size and centre (±25 mm, ±15°, ±20°) | Decides which `BASES` are inside it: the hold set above uses ±30 mm; shrink with the space |
