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
| Homing | Resolved in §1.1: the boot gives each crank only mod 22.5° (a 16:1 stage on a one-turn encoder); the integer turn comes from the landing pose and a camera cross-check, the continuous zero error from §2 |

### 1.1 Homing: which motor turn each crank is on

**The problem, in numbers.** The 42D's encoder is one motor turn absolute (14 bit, `0x35 mod 16384`; the multi-turn count is lost at power-off), the crank is 1/16 of it. So a boot knows each crank only **mod 22.5°** (unique within ±11.25°); the encoder's step is 0.0014° of crank, so the fine angle is never the problem. The crank swings −34.3…+34.6° in the task box (4 candidate turns a leg), −140…+85° in the full space (−6.2…+3.8 turns). A wrong turn is not subtle (model kinematics, IK/FK of `balance/kin.py`): one leg off by one turn moves the plate **11–17 mm / 4.5–5.7°** (home 14.8–17.3 mm / 5.3–5.7°; two turns 20–36 mm / 8–11°), and the first move to home swings that crank 22.5°.

**It splits in two.** (a) The integer turn k per leg: needs a *coarse* reference, any crank estimate better than ±11° (use ±5° as the working bar: half the window). (b) The continuous origin z (the encoder zero error): a fixed constant of the build (`0x35` is the physical angle, untouched by `0x92` or clears; belt and gears do not slip), measured once by §2 to ≤ 0.03° and stored in flash (`Cal.zero`). **So homing is only (a); (b) is not repeated at a boot**, which is why the options below can be coarse. Redo §2 (and re-reference k) after anything that can move the belt/crank relation.

| Option | New hardware, cost | Coarse accuracy / residual | Works when | Fails when |
|---|---|---|---|---|
| **A. Land on the blocks, read the known window** (the current design: `host/machine.py calibrate`, controller-g474 §6.3) | none beyond the blocks the plate rests on; cost: a procedure (always go home → power down) | the window must hold ±11°; block repeatability expected ≪ 1° **[assumed]** → 10× margin; residual 0 after (b) | clean shutdowns; a power cut that lets the plate fall onto the blocks | back-drive holds the plate up (then it is *not* on the blocks); a leg catches on the way down; a fall that ends > 11° of crank from the reference. **The sim cannot say: its back-drive is 0 (free fall, `simulation.md` placeholders); E5 on the real machine decides** |
| **B. Remember the last pose** (G474 flash: all six cranks, written at ≥ 1 Hz and at stop) | none | window ±11° around the stored cranks; residual 0 | a gearbox that holds the plate when unpowered (the opposite regime to A) | the plate moved > 11° of crank while off (fell, or was pushed); a flash write lost in the cut |
| **C. Turn counts from the camera at boot** (`ident/turns.py`: markers → plate pose → IK → round to the encoders' residue) | the marker pattern §2 already wants (printed, ~free), nothing on the drives | sim: right answer for 4 seeds × 9 poses incl. the landing pose, markers in view at all of them; all turn counts right (4 seeds × 9 poses, 0.3 px noise, z sd 0.02 rad); the margin (distance from a whole turn) reaches 0.16 of a turn, set by the unknown zero error (z sd 0.02 rad = 0.05 turn) not by the camera, against a refusal threshold of 0.25 (`turns.AMBIGUOUS`); it shrinks once §2's z is stored; a plate-pose error of 1 mm is ~0.2°, the window is 11° | any starting pose with the pattern in view (a power cut mid-task included), no motion needed | pattern occluded, camera not up (it is a USB UVC: seconds to enumerate), an unlit pattern; wrong intrinsics/extrinsics large enough to move the estimate by 5° of crank (≈ 10 mm of plate pose): §4 must come first |
| **D. Origin switch or mechanical limit per drive** (the 42D has it: `0x90` homing, IN_1 limit input, mode 0 switch / mode 1 stall at `Hm_ma` current; `servo42d/08-homing-zeroing.md`) | 6 microswitches/Hall + a flag on each crank (CAD change for the user), or a hard stop per crank; wiring to each drive's IN_1 | switch: ~0.05–0.2° repeat **[assumed]**; stall: 0.2–0.5° **[assumed]** (belt windup at 400 mA × 16); residual after a homing run ≈ that, then (b) | any power-up, no dependence on how the plate came to rest | the homing move itself: 6 cranks driven by turns into the switch with the plate on its feet (~30–40° of crank each, 1 A); stall mode needs a real crank stop, **the joint limits (R1 ±25.66° on one side) are not one and must not be hit** |
| **E. Second absolute sensor on each crank axle** (AS5600/AS5048 magnet, ≥ 6 bit is enough) | 6 sensors + I²C/SPI on the G474 + CAD for 6 magnets/mounts | coarse k is read, any boot, any pose; absolute at all times (no landing procedure at all). Residual 0 after (b) | always | a sensor/magnet fault (it must agree with A–C once: a cross-check, not a single point of trust) |
| F. Keep the count powered (supercap/UPS on the drives) | drive-side power hold-up | exact | only while the hold-up lasts | the count is volatile *in the drive*; the 42D does not keep it across a reset; not an option |

**Recommendation.** A + C together, nothing new on the drives:
1. **A** is the normal path (clean shutdown ends on the blocks; the host stores the landing cranks; boot reads `0x35`, forms k from the window).
2. **C** is the check that cannot be fooled by the plate being somewhere A did not expect: before the first move, the camera's marker pose gives k independently; A and C must agree on all six legs, else refuse to enable and say which leg. It turns every unknown in A (back-drive, a leg caught, a power cut mid-task, B's pushed plate) into a detected, recoverable case instead of a swung crank, and costs one printed pattern (needed by §2 anyway) and ~1 s of boot.
3. **D or E only if C turns out unusable on the real camera** (pattern not in view at the landing pose, cover reflections, or a boot with no light). **D** (limit switches) is the cheaper of the two and the 42D supports it natively; **E** is the one that removes the question for good. Both need the user's CAD and wiring.

**Measure on the real machine (decides A and B):** (i) power-off from home with the drives disabled: does the plate fall to the blocks, and where does each crank end (0x35 read; 10 repeats; the spread must be ≪ 11°, expected < 1°)? (ii) if it does not fall: how far does it creep in an hour (decides B)? (iii) the camera's view of the pattern at the landing pose (the same check `tests/test_ident_turns.py` makes for the model: all five markers in the image at pose 0). Accept: three power cycles from three different starting poses (home, task-box corner, landing) give the same k on all six legs, and A and C agree each time.

**[open] User's call:** whether to add hardware (D or E), and the blocks' design if A is kept (they are the only place the plate may rest; their repeatability is what A's margin rests on). Until then A + C is the plan and costs nothing.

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
1. Move to a base (`calibrate.BASES`: seven (x, y, z, yaw) poses at the corners of the space, level tilt; chosen greedy A-optimal over the grid x, y ∈ {−30, 0, 30} mm, z ∈ {−25, 0, 40} mm, yaw ∈ {−20, 0, 20}°, home-relative), place the ball at the centre, Balance for 2.2 s.
2. `level.equilibrium`: the mean setpoint over [1.0, 2.0] s after the release, accepted only if the filter's ball speed rms < 40 mm/s and its position within 15 mm of its mean; sd = √(block scatter² + 0.03°²) — 0.03° is the rolling-friction dead band **[assumed]** (sim: 2e-5 m rolling length / 21 mm ≈ 0.054° as a band; the real ball is measured in §5's drop test: place the ball on a plate tilted by a known 0.05–0.2° and see when it creeps).
3. Each hold is a row "the plate stood level at this setpoint" (`Homing.add_tilt`); `Homing.solve` (Gauss–Newton on the host's own IK/FK) gives `z` and its covariance. `Cal.zero` → `Host.cal`: the host trims by it at rest (`host/host.py _retrim`), the online level EKF adds on top.

**Why several bases.** Tilt rows at one pose fix that pose's tilt only (home tilt error 0.027° but 0.7–3.8 mm and 0.2–0.65° at other poses, 4 draws). The zero error shows as a different tilt at each (x, y, z, yaw), so tilt alone pins all six offsets, and *where* the bases are matters: the study (`ident/_study_design.py`, trace of the test poses' error covariance, mm-equivalent) gives home only 63, the first hand-picked 5 / 7 bases 2.67 / 1.87, the greedy 5 / 7 0.67 / 0.36.

| Holds (golf, z sd 0.02 rad, 4 draws, 20 test poses = 4 × 5, ball held at each base) | max pos | max rpy | rms pos | rms rpy |
|---|---|---|---|---|
| none (raw) | 3.15 mm | 1.10° | 1.27 mm | 0.43° |
| first 5 of `BASES` (`FAST`; 5 × 3 s ≈ 15 s of Balance) | **0.197 mm** | **0.022°** | 0.087 mm | 0.010° |
| all 7 (`BASES`; ≈ 25 s of Balance) | **0.159 mm** | **0.023°** | 0.072 mm | 0.009° |
| (earlier hand-picked 7 bases, for comparison) | 0.91 mm | 0.080° | 0.27 mm | 0.022° |

The solve's own 1σ over the test poses (`calibrate.check`): 5 holds 0.31–0.44 mm / 0.074–0.10° rpy / 0.033–0.040° tilt, 7 holds 0.23–0.32 mm / 0.060–0.084° / 0.026–0.032° (4 draws): the actual misses above sit well inside it. **Time to the stated residual: the whole sequence is 25–40 s including the moves between bases (the first hold alone fixes only its own pose).** The target ≤ 0.1° residual tilt is met by five bases with a factor of 4 to spare (0.022° max rpy).

**Camera pose rows (optional, to take the mm out).** A marker pattern on the plate (`ident/marker.py`; on the real machine a printed pattern, **[open]** layout) lets the camera give the plate's whole pose in *its* frame (`pose_from_pixels`) = the frame the ball is seen in. `camera.pose_rows` adds 6-row observations; combined with the ball's tilt rows the translation/yaw part of `z` that tilt cannot see is measured directly. Result in the sim (3 seeds, z sd 0.02 rad, 7 bases + marker poses at the holds' setpoints, 0.3 px noise): pos **0.019–0.028 mm, rpy 0.012–0.015°** residual over the test poses, against up to 1.0 mm / 0.19° from tilt rows alone. The ball's tilt rows are then redundant and only guard against a mis-set marker model. **Caveat:** this assumes the camera extrinsics (its pose against the plate frame) are exact; the real camera is placed with a few tenths of a degree/mm of error, which the rows would absorb into `z`. Use marker rows only after the camera's pose has been fixed against the tilt rows (they must agree to 0.1° / 1 mm); a disagreement is the camera calibration error, reported as such, not folded into the trim.

Sim parameter it sets: `SimMachine.zero` (hidden truth) ← none; on the real machine `Host.cal` (the trim) — the sim is already "right"; the residual `cov` becomes the RL domain-randomization range (§7).

## 3. Servo response per joint: td, kp, kv, ceilings, J0

| | |
|---|---|
| Measured | per leg: the delay td (host tick → the shaft starts: the F5's, the firmware's and the bus's); shared: kp, kv_eff = kv·J0/(J0 + Jr), the accelerating and braking torque ceilings' scales on the nominal 24 V tables (`balance/servo.py`); J0 from the accelerating ceiling |
| How | `ident/servo.py`: stream `excite` from home for 19 s with the host (`Recorder` log, trim = `Cal`): 0–7 s a 10-line multisine 2–79 Hz (heave ≤ 3 mm, roll ≤ 1.5°; the lines above 50 Hz alias past the 100 Hz reads on purpose, the model sees them), 7–14 s heave 8 mm and roll 3° squares at 0.307 / 0.431 s periods (incommensurate with the reads: each edge is seen at a new phase; they drive the drive to its speed and torque ceilings), 14–19 s small squares (0.5 mm, 0.08°) that ring at the loop's own frequency. `fit`: `ident/cascade.py` (a numba copy of the F5 cascade on the sent targets) least-squares onto all six legs' reads at once, in **two stages**: (1) kp, kv and per-leg td, γ (gravity/friction) on the multisine alone, where the ceilings are not reached; (2) the ceilings' scales c_acc, c_brk (and td, γ) on the whole stream with kp, kv held. Why two: the big squares' transients are modelled to ~0.07 rad of motor angle, the multisine's linear response to 0.002; fitted together the big squares bend kp, kv (kv came out 3–4× off in the J0 ×1.6 and kp ×1.25 cases, with a fit that looked better in total rms: 0.044 vs 0.049 at the true parameters). Fit ~10–30 s |
| J0 | `Fit.j0 = J0_nom / c_acc − Jr`, with Jr the load inertia the ceilings meet: `servo.effective` = the Rayleigh quotient of the host's load matrix (M less the armature through η·N²) over the crank steps the stream sent (the diagonal is wrong: six legs move together and share the plate; it gave J0 0.67× when truth was 1.0×, the quotient 1.03×). J0 and Kt are not separable without a current read: J0 here is "the rotor inertia under the bench's torque curve", the quantity the sim takes (`j0`) |
| Safety | **dry runs first**: `excite(t, scale)` with scale 0.25 then 0.5 (they do not reach the ceilings: delay and gains only), check the log's peak motor speed ≤ 1500 RPM and no 0x9D/0x3E flag before the next; only then scale 1. The full stream's heave 8 mm / roll 3° squares are the most violent move the host makes at home; hand on the supply, plate level (§2 first), 0x9D at 129° motor |
| Sets | `Plant(servo={kp, kv, td…})`, `j0` (`balance/whatif.py set_j0`), the ceiling tables' scales (`balance/servo.py`), per leg td |
| Accept (sim, hidden truth, 6 drives: nominal, J0 ×1.6, ×0.7, kv ×0.8, kp ×1.25, slow = kp ×0.7 / kv ×0.7 / td +2 ms / J0 ×1.5; `tests/test_ident_servo.py`) | **J0 within 8 % of nominal** (measured 0.00–0.04: 1.04, 1.64 for 1.6, 0.74 for 0.7, 1.54 for 1.5), **td leg mean within 0.25 ms** (misses ≤ 0.11 ms, always low: the legs differ by ±0.1 ms because each drive's tick phase differs: physical, kept per leg), **kp and kv each within 15 %** (kv measured within 7 %; kp reads 5–10 % low: 415 for 451, 509 for 563), **the stiffness kp·kv within 12 %** (measured 2–6 %). Rms residual 0.021–0.040 rad of motor (0.07–0.14° of crank) |
| **Limits** | kp reads 5–10 % low and td 0.1 ms low together (they trade: a later start, a stiffer loop): fitted as a set they reproduce the response (§6 passes on all six drives), alone they are biased: **use (kp, kv, td, c_acc, c_brk) as one set.** J0 and kv are invisible to the §6 suite (kv ×0.4–×2.5 and J0 ×1.3 move no metric): they are accepted on the parameter tolerances above, and checked on the real machine by the tap test of §6 (not built) |
| Real machine | the same log carries three things the sim assumes without data, **not extracted yet**: back-drive friction (the per-leg gravity/friction term γ; the sim has 0), the belt's compliance (the small squares' ring frequency) and the supply's sag at peak torque (c_acc/c_brk) |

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

**One command**, on the sim today and on the machine the day it exists:

```
sh tools/lane.sh 8 uv run python -m ident.validate --selftest [--case kp1.25]   # a simulated machine with a hidden drive stands in
uv run python -m ident.validate --real DIR                                      # DIR = the real machine's dossier
```

*Dossier* (`ident/dossier.py`; the same files from the real machine's `Recorder().attach(host)` and from the sim, `ident/record.py`): `cal.json` (§2's `Cal`), `servo.npz` (the §3 stream), `latency.npz` (§4), `script_<name>.npz` for `heave, tilt, sway, fast` (`host/scripts.py`) and `ring` (`suite.EXTRA`: small square waves, every edge a step), `balance_<name>.npz` for the Balance cases `offset` (ball let go at (60, −40) mm), `offset2` (−40, 30), `level` (centred) with the host's own ball estimate as `pos`.

*What it does:* (1) `analyse`: §3's fit and §4's latency from the dossier → kp, kv, td, J0, τ; (2) `refit_world`: the simulated machine those numbers describe (no zero error: the host trims it away with `cal.json`); (3) `record` runs that sim through the same scripts and Balance cases; (4) `suite.compare` per metric against `suite.TOL`; (5) a table, `report.json`, exit status 1 on any miss, and for each miss the step it points at (`validate.POINTS_AT`). Per script: crank tracking error (rms, max, after the fitted td), the encoders' peak speed, the plate's pose error against the setpoint from the markers. Per Balance case: `settle`, `max_r`, `final_rms`, `peak_tilt` (`balance/scenarios.py metrics`, on the estimate: the real machine has no truth). Tolerance = max(relative, floor): crank rms 25 % / 0.02°, crank max 30 % / 0.05°, peak speed 15 % / 0.2, plate 30 % / 0.15 mm or 0.03°, settle 30 % / 0.15 s, final rms 30 % / 0.3 mm, peak tilt 20 % / 0.3°, max_r 25 % / 3 mm (`suite.TOL`). **On the real machine add the repeat spread of the machine itself** (run each case 3×; a tolerance below 3σ of its own repeat is not a test).

**Sensitivity of the suite itself** (sim, hidden drive kp ×1.25; the refit drive perturbed one parameter at a time, 6 scripts + 3 Balance cases): kp ×0.7 fails 7 metrics, kp ×1.4 fails 1, td +1.5 ms fails 10 (crank error, then plate error), **kv ×0.4 and ×2.5 fail none, J0 ×1.3 fails none**. The suite therefore guards kp, td and the delay-like part of the drive; it cannot see kv or J0 ±30 %. Those two are held to the parameter tolerances of §3 instead (kv within 7 %, J0 within 4 %, the stiffness kp·kv within 6 % in the sim), because they set what the suite does not run: the drive's stiffness and damping against a hammer (Return; `docs/impulse-singularity.md`: stiffness k = N²η·J0·KP·KV, damping ∝ KV) and the saturation of fast moves. **The real-machine check for those is a tap test** (a finger tap on the plate, the markers' ring-down at 120 fps: frequency and decay of the 41–55 Hz drive modes, read aliased by the known sampling) — **not built**; until then they are accepted on §3's fit alone.

**Selftest results** (hidden drives, `--selftest --case`): six hidden drives (mix = kp ×0.85, td +0.7 ms, J0 ×1.3; kp ×1.25; kv ×0.8; J0 ×1.6; J0 ×0.7; slow = kp ×0.7, kv ×0.7, td +2 ms, J0 ×1.5), each with a hidden zero error (sd 0.02 rad) and a 25 ms camera: **all six PASS, every metric of all 5 scripts and 3 Balance cases inside `suite.TOL`**; latency recovered to 25.0 ms in each (24.96–24.96), J0 within 4 % (mix 1.31 for 1.3).

## 7. Randomization spec for RL: the uncertainty left after calibration

What RL may assume it does not know after steps 1–6, per parameter: the **1σ left after calibration** is the range to randomize over (sample N(0, σ) truncated at 2σ; for a bias-like parameter the sim sets the identified value as the centre). "Measured" rows come from the runs above (sim, hidden truth); **[assumed]** rows are not measured by anything built: they keep a wide prior until the procedure named is done on the machine, then narrow to what it gives.

| Parameter (sim name) | Centre | 1σ after calibration | Source of the σ | Matters to (Catch sensitivity sweep: `world` knobs `zero`, `z`, `j0`, `t_ms`, `cam_mm/deg`, `lat`, `de`) |
|---|---|---|---|---|
| Encoder zero error z, 6 cranks (`SimMachine.zero`) | `Cal.zero` | per crank **0.2–0.3°** from `Cal.cov` (5 holds 0.25–0.34°, 7 holds 0.20–0.23°): plate pose then 0.23–0.44 mm / 0.06–0.10° (model), measured misses are smaller (**0.07 mm rms / 0.009° rms; max 0.16 mm / 0.023°**, 7 holds): sample from `Cal.cov` and the pose error is ~3× conservative | §2 | `zero`, `z`, level: the largest single loss (Catch 65 → 95 %) |
| Home tilt after calibration | 0 | ≤ 0.015° (measured, golf, 4 draws) | §2 | Balance, Catch |
| Dead band of the rolling friction (`level.FLOOR`) | 0.03° **[assumed]** | ±0.03° until §5's tilt ladder | §2, §5 | the level's floor |
| Camera latency (`CameraSpec.latency`) | fitted | sim **0.03 ms**; real ±0.5 ms (3 repeats) | §4 | `t_ms`, `lat` |
| Camera noise (`noise_px`, `noise_d_px`) | fitted | ±10 % | §4 | `cam_mm`, Balance's filter |
| Camera extrinsics / intrinsics (`rig.json camera`) | fitted | 0.3 px residual rms **[not built]**: until then ±1 mm / ±0.5° | §4 | `cam_mm`, `cam_deg` |
| Drive delay td, per leg (`servo.td`) | fitted per leg | **0.15 ms** on the mean (measured ≤ 0.11 ms, low); legs ±0.1 ms about it (tick phase, physical) | §3 | tracking, Return timing |
| kp, kv (`servo.kp`, `servo.kv`) | fitted set | **±10 % (kp, biased low 5–10 %: centre on the fit, widen upward), ±7 % (kv), stiffness kp·kv ±6 %**; sample as one set with c_acc, c_brk | §3 | tracking, the hammer response (Return) |
| Rotor inertia J0 (`j0`) | `Fit.j0` | **±5 %** (measured max miss 4 %, test bound 8 %) | §3 | `j0` (Catch swept ×0.5, ×2) |
| Torque ceilings c_acc, c_brk | fitted | ±8 % (they carry J0's error) | §3 | saturation |
| Ball restitution e(v_n) (`balance/ball.py`) | `law.json` | ±3 % at every v_n (synthetic: 12 mm/s arc noise, 72 throws) | §5 | Return, Catch bounce |
| Ball slip fraction λ (`law.json`) | fitted | ±0.15 | §5 | Return |
| Ball friction μ | prior of `law.json` | **not narrowed**: contacts stick, μ is unidentifiable in the strike regime (`slid` 1/120) | §5 | Return's spin |
| Plate mass / inertia **[assumed]** | CAD | ±10 % until weighed; weigh the moving plate + camera + cover once (kitchen scale, ±1 g → ±0.2 %) | before §3 | J0-like torque scale, Jr |
| Back-drive friction per crank **[assumed]** | 0 (sim) | 0–0.15 N·m (0.146 N·m is gravity at home) until the power-off test (§1.1 measure (i)); the answer also sets whether homing option A holds | §1.1, §3 | safety, the landing |
| Belt compliance, gear efficiency **[assumed]** | CAD / 0.9 | wide until §3's log is mined for them | §3 | bandwidth, torque |

**Rules for the RL range.** (1) Draw z from `Cal.cov` rather than a scalar: it is correlated (a few combinations of the six cranks are what the holds cannot see). (2) Everything marked fitted is a *set* from one log (§3): draw the set's scale factor, not each member independently. (3) Narrow a row only by a measurement in this file; a tolerance set by a mode (the Catch/Return/Balance requirement lists, not yet received) overrides the 2σ range if it is tighter, and then the procedure above is what has to deliver it: the margin between the two is the number to look at.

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
