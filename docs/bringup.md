# Bring-up and identification: first power-on to a sim that is refit and validated

> Phase 1 measures the real machine and refits the sim; the Balance mode must never be trained or tuned on an uncalibrated sim. The estimators are the package `ident/`: they read **logs** (`host/tapes/runlog.py` `Run`: what the host sent, what the encoders read, what the camera saw) and so run the same on the simulated machine and on the real one. Each was validated against a hidden truth injected into the sim (the `tests/test_ident_*` files); the numbers below are those runs. What is ASSUMED until the real machine says is marked **[assumed]**. Hardware choices that are the user's (CAN address ↔ leg, camera board orientation) are **[open]** and stay open.
>
> Scope: Balance only (the `trial` flag in `host/contract/modereg.py` MODES).

## 0. Rules for every step

| Rule | Why |
|---|---|
| Record everything: `Recorder().attach(host, machine)` (works on `Host` for both machines), `Run.save("<step>.npz")`; the analysis reads files. A read is a new G474 stamp (`Run` keeps `stamp` and the clock fit's `theta`; `read_t = stamp − theta` moves with every STATUS and is not an identity: 74 % of a real run's ticks looked like reads, 59.5 Hz were); `Run.reads` / `intervals_ms` / `stale` / `follow_stalls` and `host/link/reads.py` are the one definition (old files without `stamp`: a jump of 2 ms) | lessons-from-1.0 E: no thinking from memory, no filtered logs |
| Order matters (§0.1); step `level` runs **twice**: coarse at first power-on, final after `servo` and `latency` | level needs a held ball; servo and latency need a trim |
| Power-down only from home → landing pose (never at tilt) | 1.0 fell 65 mm from pitch 23° |
| Speed: motor ≤ 1500 RPM until `servo` clears it (K8 limit cycle), 0x9D set (129° motor, `FW_STALL_ERR` in `fw_cfg.h`) before any F5 stream | servo42d-model §6, §8 |
| First moves are small (±2° crank, 1 s) and the plate is within reach of a hand on the supply | no data yet on back-drive (`simulation.md` placeholder list) |

Output of the whole sequence: `calibration.json` (`host/cal/calib.py` file: `legmap`, `sign`, `turns`, `zero`), the drive per leg, the camera latency/noise/extrinsics; then `ident/suite.py` compares sim and real. The ball's restitution and friction are not measured by any step (§5).

## 0.1 Runbook: one CLI, first power-on to the validated sim (`ident/bringup.py`)

`uv run python -m ident.bringup <step> [--sim | --real] [--json] [--dir D]`; also `status`, `next`, `apply`, `runbook` (this table), `all --sim [--upto STEP]`, `<step> --plan` (the poses of `level`, `level-final`, `camera`). The step list is `host/cal/bringup_steps.py` `STEPS` (the single source of this table). A step **reads recorded runs** from `<dir>/runs/` (the files a `Recorder` leaves on the host), runs the estimator, checks the gate below, and writes the result with its provenance (date, run files, estimator version, every check) into `<dir>/calibration.json` (`host/cal/calfile.py`). A failed gate stores the failure and **no numbers**. A step is `stale` when something it was fitted on was redone after it (`status`); `next` prints the next step, what the human does and what is open. `--sim` first records a simulated machine whose hidden truth (`ident/truth.py`) the steps are not told; `--real` analyses what the human recorded and, when a file is missing, prints exactly what to record (exit 3). Exit status: 0 gate passed, 1 gate failed, 2 not runnable (a predecessor is not done), 3 a recording is missing. The simulated and the real calibration never share a file (`design/out/bringup/sim`, `calibration/`).

`calibration.json` is **`host/cal/calib.py`'s file** (`version`, `legmap[leg]` = CAN address, `sign[leg]`, `turns[leg]`, `zero[leg]` rad, `meta`): the orchestrator derives those four from the steps' sections as each becomes known and runs `host.cal.calib.validate` on them at every save, so a step whose result the host would refuse fails its own gate. `--real` writes the file the host reads (`host.cal.calib.default_path()`: `SP2_CALIBRATION`, else `<state>/calibration.json`); recordings go to `design/out/bringup/runs`. `can` is not recorded from a link by the bring-up flow (it would open the G474 a second time): the operator records it by hand (`RECIPE_CAN`), or the hub records it. The real link goes through the host's own gate (`machsel.gate`): the file must validate and match the rig's geometry stamp (`host/link/calgeom.py`), else the link is refused with the host's message; there is no human sign-off and no identity fallback on a real link (`emu` keeps it: the emulator is wired as the plant is).

| # | Step (CLI) | Gate | Human does | [open] / user's call |
|---|---|---|---|---|
| 1 | `can` Wiring and CAN check (§1) | state off/on, no fault, no tripped drive, 6 reads, encoders repeat ≤ 0.05°, 6 distinct addresses, TEC = REC = 0 | Supply on, plate on its blocks; poll the Machine for 0.5 s (`poll_can`) with TEC/REC and the drive addresses | CAN address ↔ leg is wiring (step 3 measures it) |
| 2 | `h5` H5 power-off back-drive test (§1.1, §9 H5) | ≥ 10 repeats, the plate fell (≥ 2° of crank), landing spread ≤ 1° (warn to 5.6°, the half window) | Hand on the supply: home, record 0x35, release the drives, wait, record again; 10 times; if it did not fall, hold it an hour (creep) | Homing A vs B / D / E and the blocks' design (H4) |
| 3 | `legmap` Leg mapping and direction (§1) | +3° and −3° name the same leg and sign for every address, 6 distinct legs, cos ≥ 0.97 (gap ≥ 0.15), response ≥ 0.6× the model | Marker camera on, plate at home: step each address ±3° (others held, ≤ 1 A); average the markers on each hold | none: the camera checks decide |
| 4 | `homing` Turn counts, A (blocks) + C (camera) (§1.1) | A and C agree on all six turn counts, margin < 0.25 turn (warn from 0.16), boot cranks near H5's landing, all markers in view | Boot from the blocks, camera on: record the six cranks the boot resolved and the marker pixels | Hardware D / E only if C is unusable (H4) |
| 5 | `level` Level / tilt / homing residual, coarse (§2) | 7 holds all held; residual tilt ≤ 0.1°, pose ≤ 1.0 mm / 0.25° (1σ over the test poses), crank sd ≤ 0.25° | 7 Balance holds (`calibrate.BASES`, `level --plan`): ball by hand at the centre, let go, Balance 2.2–3.2 s | Real rolling dead band (0.03° assumed, `level.FLOOR`, §8 #4); workspace size (§8 #7) |
| 6 | `servo` kp, kv, td, ceilings, J0 + the tap (§3, §6) | dry runs at scale 0.25 then 0.4 first (`servo --scale S`: peak ≤ 1500 RPM, no 0x9D/0x3E); kp, kv, J0 within 0.5–2× the fitted drive; td ≤ 4 ms (warn to 6); tap misfit ≤ 0.2 | Level plate, hand on the supply, 0x9D = 129°: the dry streams, the full 19 s stream, the hammer tap (soft mallet, H6) | Back-drive friction, belt compliance, supply sag are in the log, not extracted (§8 #6) |
| 7 | `latency` Camera latency (§4, H7) | **τ ≤ 30 ms, else STOP and report (do not tune around it)**; 3 repeats sd ≤ 0.5 ms (warn to 3 ms, then the early end is used); residual ≤ 1 px | Plate level, markers on: the 5 s multisine shake, 3 times | If τ > 30 ms the camera / mode is the user's call (H7) |
| 8 | `camera` Noise, intrinsics, extrinsics (§4, §4.1) | residual ≤ 0.3 px (warn to 0.6); two pose subsets agree ≤ 0.3 mm; noise ≤ 1 px (warn to 2); eye < 10 mm, turn < 3°, \|Δf\| < 3 % | Marker pattern lit: the plate at the 24 poses of `calibrate.CAM_POSES` (`camera --plan`), 1.5 s each; a still plate ≥ 50 frames | Pattern layout (§8 #3), 102° diagonal vs horizontal (§8 #2), distortion / acrylic (§8 #9) |
| 9 | `level-final` Level, final (§2) | 14 holds all held; tilt ≤ 0.1°, pose ≤ 0.5 mm / 0.12°, crank sd ≤ 0.25° | The same holds at the 14 bases of `calibrate.PLAN` (each hold records the host trim in force) | Real dead band ≤ 0.03° (§8 #4) |
| 10 | `validate` Sim-vs-real suite (§6) | every metric of 5 scripts, 3 Balance cases and the hold-out tap inside `suite.TOL` | Record the scripts, Balance cases and tap2 (3 repeats each) into `runs/` | A miss names the step to redo (`validate.POINTS_AT`); no RL on a sim that failed it |

On the real machine the recording is the human's today: `Recorder().attach(host, machine)` + `Run.save('<dir>/runs/<name>.npz')` (each step's missing-file message gives the names and the recipe). The bring-up flow does not drive the link itself; the link is the served machine's (§1.2).

### 0.2 Dry run on the simulated machine (`ident/dryrun.py`)

`sh tools/run.sh -m 0.7 -o design/out/bringup/dry 2 env SP2_WORKERS=2 uv run python -m ident.dryrun --dir design/out/bringup/dry --balance-seeds 6`: draws a hidden machine (`ident/truth.py`: crank zero errors, drive kp/kv/J0, camera eye/turn/f/pp and latency, wiring, the human's tape), runs the steps `--sim` in order, applies the file and starts Balance on it two ways: **uncal** (this machine, nominal host) and **cal** (this machine, calibrated host), against the **ref** (the sim as the benches draw it). Seed 0, case `mix`, run 2026-10-29 (felix; every recovered value below is the same to the digits shown): all gates PASS:

| Recovered vs the hidden truth | Value |
|---|---|
| leg table, turn counts | exact (6/6, 6/6) |
| crank zero error | rms 0.047°, max 0.079° |
| plate pose left over the test poses | 0.065 mm, 0.012° |
| camera plate-plane error (left at the rig: 2.87 mm) | 0.113 mm rms (0.131 mm at 60 mm) |
| latency | +0.09 ms |
| servo kp, kv, J0 (fitted / true), td | 0.982, 1.016, 1.029; −0.05 ms |
| camera noise (est / true) | 0.507 / 0.506 px |

| Session | ref | uncal | cal |
|---|---|---|---|
| Balance, final r max over 6 seeds | 0.09 mm | 2.98 mm | 0.22 mm |

Findings the dry run produced: (1) the dry ladder 0.25 then 0.5 violated its own gate on the simulated drive (peaks 1031 and 1595 RPM): the ladder is 0.25 then 0.4 (1031, 1414 RPM). (2) H5 on the sim has several stable resting configurations: a landing spread over 1° is possible from some start poses, so the gate is measured from a few mm around home. (3) The simulated plant starts at its model zero, so `peak_rpm` skips the first 0.25 s.

## 1. CAN, leg mapping, direction, homing — structure, not numbers

| | |
|---|---|
| Measured | bus health (TEC/REC = 0; the HEALTH frame's `tec／rec`, controller-g474 §11.2), each drive's address, firmware, 0x35 single-turn angle at the landing pose, which leg an address moves and which way +q turns it |
| How | Bus: lessons-from-1.0 A (no-ack `8C 00 00`, **one unanswered request per drive**, 500 kbit/s, G474 three buses × two drives; `controller-g474.md`). Mapping: with the marker camera (§4) on, step **one** drive by +3° crank (others holding, current ≤ 1 A) and read the plate's pose change; `ident/legmap.py` `match` names the leg and sign whose Jacobian column explains it (cos ≥ 0.99, runner-up ≤ 0.8 in the synthetic test; smallest angle between two legs' columns at home is `confusable` ≥ 20°) |
| Safety | ≤ 1 A, ±3°, others held; abort on any drive state ≠ on |
| Sets | the address → leg table and sign (firmware, **not** the sim: the sim's legs are indexed by the CAD) |
| Accept | six steps each name a distinct leg; reverse step gives the opposite sign; 0x35 at the stops reproduces to ± 1° crank on a re-boot |
| **[open]** | The CAN address ↔ leg mapping and the direction convention are the user's call. The detector reports what the plate did; the user confirms it against the wiring and signs it off |
| Homing | Resolved in §1.1: the boot gives each crank only mod 22.5° (a 16:1 stage on a one-turn encoder); the integer turn comes from the landing pose and a camera cross-check, the continuous zero error from §2 |

### 1.1 Homing: which motor turn each crank is on

**The problem, in numbers.** The 42D's encoder is one motor turn absolute (14 bit, `0x35 mod 16384`; the multi-turn count is lost at power-off), the crank is 1/16 of it. So a boot knows each crank only **mod 22.5°** (unique within ±11.25°); the encoder's step is 0.0014° of crank, so the fine angle is never the problem. The crank swings −34.3…+34.6° in the task box (4 candidate turns a leg), −140…+85° in the full space (−6.2…+3.8 turns). A wrong turn is not subtle (model kinematics, IK/FK of `kin/crank.py`): one leg off by one turn moves the plate **11–17 mm / 4.5–5.7°** (home 14.8–17.3 mm / 5.3–5.7°; two turns 20–36 mm / 8–11°), and the first move to home swings that crank 22.5°.

**It splits in two.** (a) The integer turn k per leg: needs a *coarse* reference, any crank estimate better than ±11° (use ±5° as the working bar: half the window). (b) The continuous origin z (the encoder zero error): a fixed constant of the build (`0x35` is the physical angle, untouched by `0x92` or clears; belt and gears do not slip), measured once by §2 to ≤ 0.03° and stored in flash (`Cal.zero`). **So homing is only (a); (b) is not repeated at a boot**, which is why the options below can be coarse. Redo §2 (and re-reference k) after anything that can move the belt/crank relation.

| Option | New hardware, cost | Coarse accuracy / residual | Works when | Fails when |
|---|---|---|---|---|
| **A. Land on the blocks, read the known window** (the current design: `host/machine/machine.py calibrate`, controller-g474 §6.3) | none beyond the blocks the plate rests on; cost: a procedure (always go home → power down) | the window must hold ±11°; block repeatability expected ≪ 1° **[assumed]** → 10× margin; residual 0 after (b) | clean shutdowns; a power cut that lets the plate fall onto the blocks | back-drive holds the plate up (then it is *not* on the blocks); a leg catches on the way down; a fall that ends > 11° of crank from the reference. **The sim cannot say: its back-drive is 0 (free fall, `simulation.md` placeholders); H5 on the real machine decides** |
| **B. Remember the last pose** (G474 flash: all six cranks, written at ≥ 1 Hz and at stop) | none | window ±11° around the stored cranks; residual 0 | a gearbox that holds the plate when unpowered (the opposite regime to A) | the plate moved > 11° of crank while off (fell, or was pushed); a flash write lost in the cut |
| **C. Turn counts from the camera at boot** (`ident/turns.py`: markers → plate pose → IK → round to the encoders' residue) | the marker pattern §2 already wants (printed, ~free), nothing on the drives | sim: right answer for 4 seeds × 9 poses incl. the landing pose, markers in view at all of them (0.3 px noise, z sd 0.02 rad); the margin (distance from a whole turn) reaches 0.16 of a turn, set by the unknown zero error (z sd 0.02 rad = 0.05 turn) not by the camera, against a refusal threshold of 0.25 (`turns.AMBIGUOUS`); it shrinks once §2's z is stored; a plate-pose error of 1 mm is ~0.2°, the window is 11° | any starting pose with the pattern in view (a power cut mid-task included), no motion needed | pattern occluded, camera not up (USB UVC: seconds to enumerate), an unlit pattern; wrong intrinsics/extrinsics large enough to move the estimate by 5° of crank (≈ 10 mm of plate pose): §4 must come first |
| **D. Origin switch or mechanical limit per drive** (the 42D has it: `0x90` homing, IN_1 limit input, mode 0 switch / mode 1 stall at `Hm_ma` current; `servo42d/08-homing-zeroing.md`) | 6 microswitches/Hall + a flag on each crank (CAD change for the user), or a hard stop per crank; wiring to each drive's IN_1 | switch: ~0.05–0.2° repeat **[assumed]**; stall: 0.2–0.5° **[assumed]** (belt windup at 400 mA × 16); residual after a homing run ≈ that, then (b) | any power-up, no dependence on how the plate came to rest | the homing move itself: 6 cranks driven by turns into the switch with the plate on its feet (~30–40° of crank each, 1 A); stall mode needs a real crank stop, **the joint limits (R1 ±25.66° on one side) are not one and must not be hit** |
| **E. Second absolute sensor on each crank axle** (AS5600/AS5048 magnet, ≥ 6 bit is enough) | 6 sensors + I²C/SPI on the G474 + CAD for 6 magnets/mounts | coarse k is read, any boot, any pose; absolute at all times (no landing procedure at all). Residual 0 after (b) | always | a sensor/magnet fault (it must agree with A–C once: a cross-check, not a single point of trust) |
| F. Keep the count powered (supercap/UPS on the drives) | drive-side power hold-up | exact | only while the hold-up lasts | the count is volatile *in the drive*; the 42D does not keep it across a reset; not an option |

**Recommendation.** A + C together, nothing new on the drives:
1. **A** is the normal path (clean shutdown ends on the blocks; the host stores the landing cranks; boot reads `0x35`, forms k from the window).
2. **C** is the check that cannot be fooled by the plate being somewhere A did not expect: before the first move, the camera's marker pose gives k independently; A and C must agree on all six legs, else refuse to enable and say which leg. It turns every unknown in A (back-drive, a leg caught, a power cut mid-task, B's pushed plate) into a detected, recoverable case instead of a swung crank, and costs one printed pattern (needed by §2 anyway) and ~1 s of boot.
3. **D or E only if C turns out unusable on the real camera** (pattern not in view at the landing pose, cover reflections, or a boot with no light). **D** (limit switches) is the cheaper of the two and the 42D supports it natively; **E** is the one that removes the question for good. Both need the user's CAD and wiring.

**Measure on the real machine (decides A and B):** (i) power-off from home with the drives disabled: does the plate fall to the blocks, and where does each crank end (0x35 read; 10 repeats; the spread must be ≪ 11°, expected < 1°)? (ii) if it does not fall: how far does it creep in an hour (decides B)? (iii) the camera's view of the pattern at the landing pose (the same check `tests/test_ident_turns.py` makes for the model: all five markers in the image at pose 0). Accept: three power cycles from three different starting poses (home, task-box corner, landing) give the same k on all six legs, and A and C agree each time.

**[open] User's call:** whether to add hardware (D or E), and the blocks' design if A is kept (they are the only place the plate may rest; their repeatability is what A's margin rests on). Until then A + C is the plan and costs nothing.

### 1.2 Connecting the host to the G474 (the real link)

Code: `host/machine/realmachine.py` (the `Machine` over a serial/CDC device), `host/link/wire.py` (the byte format, one codec for the host, the emulator and the firmware; `wire.ACTIONS` are the power actions), `host/served/realrun.py` (the 800 Hz tick on the wall clock), `host/served/realsession.py` (the real-link `Session` the server owns: connect, power, the safety rules; a library, it has no CLI), `host/served/realcmd.py` and `host/session/powerverb.py` (the served machine's commands), `host/cal/calib.py` (the file below). The served machine is `host/server.py`; its commands are the verb table, driven by `host/client` (sync API + CLI). Design: [architecture.md](architecture.md) "實機與模擬機".

**1. Rehearse on the emulator first** (no hardware; the same host code over a pty to the C firmware, the one the board runs, on the plant and six drive models; `--machine emu`, the default):

```
uv run python -m host.server 8731 --machine emu            # the server owns the emulated link; --scale < 1 runs it slower than the wall clock
uv run python -m host.client --hub emu:8731 verbs          # what this hub takes (type, action, lease, args)
uv run python -m host.client --hub emu:8731 power enable   # then the hold / Balance verbs from `verbs`
```

Tests: `tests/test_real_emu.py` (cold boot, enable, hold, stop, resume; Balance hold; a lost uplink; a dead G474), `tests/test_emu_stall.py` (SIGSTOP: a short stop is no loss; past `EMU_HANG` the loss and the reconnect), `tests/test_clock_cap.py` (the link clock's cap), `tests/test_emu_hang.py` (the silent F5 hang injected: fault, release, Enable), `tests/test_realmachine.py` (the supervision against a scripted G474), `tests/test_wire.py`.

**2. The calibration file** (the host refuses `real:` without it, naming the step that makes the missing part). `<state>/calibration.json` (or `SP2_CALIBRATION=<path>`; the state-dir rule is in `workflow.md`), written by the bring-up flow:

```
{"version": 1,
 "legmap": [1,2,3,4,5,6],      # §1: CAN address of leg i (ident/legmap.py; the user signs it off against the wiring)
 "sign":   [1,-1,1,-1,1,-1],   # §1: +1 if +q turns leg i's motor forward
 "turns":  [0,0,0,0,0,0],      # §1.1: whole crank turns off (ident/turns.py)
 "zero":   [0,0,0,0,0,0],      # §2: encoder zero error, crank rad (host/cal/homing.py -> Host.cal)
 "meta":   {}}                 # anything
```

`legmap`, `sign`, `turns` go to the G474 in a CONFIG frame at connect, only if it reports another CRC **and** its state is `off`/`booting` (it answers CONFIG ok=0 in any other state: a map changed under powered drives would swing a crank 22.5° or turn a leg the wrong way). A powered G474 holding another CRC is **not** connected to: the error says to stop and release it (safe at any normal pose: the gearbox holds the plate) or power-cycle it. It reports the CRC of what it holds in every STATUS and the host does not drive a G474 that holds another. `zero` stays on the host. `host.cal.calib.validate/load/save` check it (permutation, ±1, integers, |zero| < 0.2 rad: a bigger "zero" is a wrong turn count). There is no sign-off: whatever validates opens the real machine. `meta.fw` (int or `"0x…"`) names the firmware hash the G474 must report; another is refused, without it the hash is only logged.

**3. Connect**

```
ls /dev/cu.usbmodem*                                              # the G474's CDC port
uv run python -m host.server 8731 --machine real:/dev/cu.usbmodemXXXX --log design/out/bringup/link.jsonl
uv run python -m host.client --hub real verbs                     # `--hub real` must be literal: a lease command on a real hub needs it
uv run python -m host.client --hub real power enable
```

The lease (`hwc.serve.lease`, `host/session/leasing.py`) says who commands: everyone watches; a `claim` (sent by each client on every `hello.leaseRenewS`) takes or renews it, Stop is every page's, a refused command is answered `Refused` with the holder. A script or agent is one more page of that server. `--log` also writes every byte both ways to `<log>.raw.<n>` (`host.link.linklog.replay`). Every STATUS carries the firmware's source hash (`fw`): the log records it at connect and whenever it changes. The session opens only once every leg reads valid and the host has mapped the clock (`host/session/ready.py`: `READY_TIMEOUT` 15 link s, else the error names the legs or the clock); a machine it finds `on` is told `stop` (never resumed: `power enable` is the operator's). The port is opened exclusively (a second host process is refused).

**The dry-run ladder** is enforced by the server, per server session (`host/safety/ladder.py`: `FIRST_SCALE` 0.25, `RUNG` 1.6; `host/served/realscripts.py` `max_scale`): a scale is at most max(0.25, 1.6 × the largest scale this session has run to its END; a Stop, a lost page or a refusal does not count), and at most 1. So 0.25, then 0.4, 0.64, 1.0; a restart of the server starts over. A recording's name is a file in `design/out/runs`: `index` and an existing name are refused.

**4. First powered steps (order matters, a hand on the supply, §0 rules apply)**: `status` (state `off`, six finite encoder reads, `link.bad` = 0, `link.missed` ~ 0) → `power enable` (holds where it lies) → hold → `power stop` (braked, holding) → `power enable` again. `release` has no pose guard: at any pose the machine reaches, 2.0's 16:1 gearbox holds the released plate by its friction or lets it sink a little (12-01; the 5° tilt guard was 1.0's, which had no gearbox). Only the state and the firmware's at-rest rule refuse it. Powering down is home → landing pose → release; the host has no landing-pose notion yet (the blocks' design is §1.1's open call), so z is not guarded. SIGTERM/SIGHUP/Ctrl-C on the server stop the drives (braked, holding) and let the port go.

**5. What the link does when it breaks (verify each on the real machine once, with the plate level and low)**: unplug the USB cable with the drives on → the host reports `fault: link lost` within 50 ms, the G474 (silent PC, 250 ms) faults and holds (STATUS stays 800 Hz in every state; a G474 that stops *applying* TARGETs, `STATUS.tgt` standing still, is read as lost too); replug → the host reconnects, the machine reads `fault`/`stopped`, nothing re-enables by itself; `power clear`/`enable` is the operator's. Kill the host process → same on the G474's side (`close` sends `stop` when it can). Frames are not written while the status is stale (the host then extrapolates the last reads; in the emulator that sagged a platform held at home by 5 mm / 1.2° before the rule, 30 µm after). **Not measured, to measure here:** real USB latency and jitter (the sim assumes `host/link/usb.py` LATENCY 0.125–1.125 ms, `TICK_JITTER` 30 µs, ASSUMED; `Session.report()["tick"]` gives the host's tick lateness p50/p99/max, `link.max_gap` the longest STATUS gap, `link.missed` lost STATUS frames), whether the OS keeps 800 Hz on this Mac under load (`overruns`).

## 2. Plate level, tilt and the homing residual (the largest single loss)

| | |
|---|---|
| Measured | per crank the encoder zero error `z` (6 offsets, `Cal.zero`), from the plate's tilt at several bases |
| How | `host/cal/levelhold.py`, `host/cal/calibrate.py`, sim driver `ident/sim.py balance_at`; §2 steps 1–3 below. Steps `level` (7 holds) and `level-final` (14 holds) |
| Safety | ball held by Balance, plate level, one base at a time; `level --plan` lists the bases |
| Sets | `Cal.zero` → `Host.cal` (the host trims by it at rest, `host/session/host.py _retrim`); the online level EKF adds on top |
| Accept | §0.1 gates: residual tilt ≤ 0.1° and pose ≤ 1.0 mm / 0.25° (coarse), ≤ 0.5 mm / 0.12° (final) |

**What the sim shows.** A hidden encoder zero error `z` (6 crank offsets) makes the plate stand at `FK(IK(sp) + z)`: 0.5–1° of tilt at home and mm-level offsets across the workspace for z ~ N(0, 0.02 rad) (raw residual over 20 test poses: **max 3.1 mm / 1.10°, rms 1.27 mm / 0.43°**). A level plate is the first thing to fix: the zero error is what limits Balance's standing error after a disturbance.

**Candidates tried** (sim, hidden z, golf and ping-pong ball, 8 runs):

| Procedure | Result | Verdict |
|---|---|---|
| Balance's KF bias state → tilt | after 8 s the bias is still ramping (−17 → −63 mm/s², `bias_walk`); not converged | too slow; also absorbs ball-model error |
| Contacts (`host/rules/level.py` EKF) | needs throws; ~1 contact per throw; the existing online path | keep for drift; not the bring-up |
| **A ball held at rest by Balance: the mean setpoint of the hold** | true plate tilt ≤ 0.06° at 0.5 s after the release, ≤ 0.026° from 1 s on (8 runs), whatever the zero error (up to 0.76°) | **chosen** |
| Rolling-acceleration regression (ball released at rest on a held tilt) | would give 0.01° statistically in 0.5 s (σ_a ≈ 1 mm/s² vs 12 mm/s² per 0.1°) but its scale needs the ball's k and it needs a re-centre after every pulse | not built: Balance already does the re-centering |

**Procedure:**
1. Move to a base of `calibrate.PLAN` (level tilt; x, y, z, yaw spread over the motion space: **14 distinct bases**, greedy A-optimal over the grid x, y ∈ {−30, −15, 0, 15, 30} mm, z ∈ {−25, −10, 5, 20, 40} mm, yaw ∈ {−20, 0, 20}° home-relative, **restricted to the 315 of 375 grid poses the host certifies** (`space.runtime.Space.check`, error ball included; `tests/test_ident_sim.py` pins that every plan base and camera pose is certified)), place the ball at the centre, Balance for 2.2 s. **Default: all 14 holds, a fresh tilt reading each** (a base once, not twice: a repeat repeats its placement bias, the rolling dead band, instead of averaging it). Per-crank zero error over 16 hidden worlds through the driver: **0.057° rms, max 0.14°** with 14 holds, 0.070° / 0.16° with 7 (`calibrate.BASES`, the plan's first 7), 0.110° / 0.27° with 5 (`PLAN[:5]`). **The real-machine figure is at least the model's**, which assumes the 0.03° rolling dead band as noise and as a bias per base: 14 distinct bases 0.099° (noise alone) / **0.140° (with a 0.03° placement bias per base)**, 7 bases 0.171° / 0.232°, 5 bases 0.29° / 0.36° (39 draws, kinematics, `tests/test_ident_homing.py`): plan with **0.14°**. Bench time: the sim's holds are 2.2–3 s each, 14 holds ≈ 50–80 s of machine time with the moves; the real cost is putting the ball at the centre by hand before each release, ~15 s a hold **[assumed]**, so **≈ 4–5 min in all**.
2. `level.equilibrium`: the mean setpoint over [1.0, 2.0] s after the release, accepted only if the filter's ball speed rms < 40 mm/s and its position within 15 mm of its mean; sd = √(block scatter² + 0.03°²) — 0.03° is the rolling-friction dead band (`level.FLOOR`) **[assumed]** (sim: 2e-5 m rolling length / 21 mm ≈ 0.054° as a band; measure it on the real plate by a tilt ladder of 0.05–0.2°, §8 #4).
3. Each hold is a row "the plate stood level at this setpoint" (`Homing.add_tilt`); `Homing.solve` (Gauss–Newton on the host's own IK/FK) gives `z` and its covariance.

**Why several bases.** Tilt rows at one pose fix that pose's tilt only (home tilt error 0.027° but 0.7–3.8 mm and 0.2–0.65° at other poses, 4 draws). The zero error shows as a different tilt at each (x, y, z, yaw), so tilt alone pins all six offsets, and *where* the bases are matters: the design trace (trace of the test poses' error covariance, mm-equivalent) gives home only 63, and for the certified distinct bases 5 / 7 / 14: 0.81 / 0.34 / 0.13.

| Holds (through the driver, golf, z sd 0.02 rad, 16 hidden worlds, 5 test poses) | max pos | max rpy | rms pos | rms rpy |
|---|---|---|---|---|
| none (raw) | 2.18 mm | 1.36° | 1.27 mm (mean) | 0.63° (mean) |
| first 5 of `PLAN` (≈ 15 s of Balance) | 0.273 mm | 0.047° | 0.094 mm | 0.013° |
| first 7 (`BASES`; ≈ 25 s) | 0.167 mm | 0.034° | 0.060 mm | 0.010° |
| **all 14 (the default plan; ≈ 50–80 s)** | **0.134 mm** | **0.025°** | **0.052 mm** | **0.008°** |

The solve's own 1σ over the test poses (`calibrate.check`, 14 holds): 0.135 mm / 0.038° rpy / 0.016° tilt: the actual misses above sit well inside it (2–3×).

## 3. Servo response per joint: td, kp, kv, ceilings, J0

| | |
|---|---|
| Measured | per leg: the delay td (host tick → the shaft starts: the F5's, the firmware's and the bus's); shared: kp, kv_eff = kv·J0/(J0 + Jr), the accelerating and braking torque ceilings' scales on the nominal 24 V tables (`hw/servo.py`); J0 from the accelerating ceiling |
| How | `ident/servo.py`: stream `excite` from home for 19 s with the host (`Recorder` log, trim = `Cal`): 0–7 s a 10-line multisine 2–79 Hz (heave ≤ 3 mm, roll ≤ 1.5°; the lines above half the reads' rate alias on purpose, the model sees them: the real board's default read rotation measured 59.4 Hz (`host/link/reads.py`), so ≈30 Hz and the 31, 43, 61, 79 Hz lines; the beat build reads ~95–100 Hz, so ≈50 Hz and 61, 79 Hz), 7–14 s heave 8 mm and roll 3° squares at 0.307 / 0.431 s periods (incommensurate with the reads' rhythm: each edge is seen at a new phase; they drive the drive to its speed and torque ceilings), 14–19 s small squares (0.5 mm, 0.08°) that ring at the loop's own frequency. `fit`: `ident/cascade.py` (a numba copy of the F5 cascade on the sent targets) least-squares onto all six legs' reads at once, in **two stages**: (1) kp, kv and per-leg td, γ (gravity/friction) on the multisine alone, where the ceilings are not reached; (2) the ceilings' scales c_acc, c_brk (and td, γ) on the whole stream with kp, kv held. Why two: the big squares' transients are modelled to ~0.07 rad of motor angle, the multisine's linear response to 0.002; fitted together the big squares bend kp, kv (kv came out 3–4× off in the J0 ×1.6 and kp ×1.25 cases, with a fit that looked better in total rms: 0.044 vs 0.049 at the true parameters). (3) **`fit_joint`: the tap** (§6, `ident/tapfit.py`): kp, kv and J0 are re-solved against the ring-down of a hammer tap, because the multisine reads kp 5–10 % low and its J0 comes from a ceiling that cancels against that bias (J0 ×1.3 vanished into it). The vertical tap rings several modes (a 41–55 Hz cluster and others, in shares that change with the drive): no single (f, σ) is a smooth function of the drive (a quadratic surface of f, σ over (kp, kv, J0) missed by 3.4 % / 8 %, a one-mode fit scattered 3–4 %), so the waveform itself is matched against **the simulated machine's own crank trace of the same hammer** (`sim.tap_trace`, a plant run per candidate, cached), each leg its own amplitude, the time shift solved out per candidate (`tapfit.profiled`; as a least-squares unknown stepped by 0.2 s it had wrecked the fit). Residual rows: waveform / 0.02 and the stage-1 kp, kv_eff (SD 10 %) and ceiling J0 (SD 6 %) as priors; 3 unknowns, finite-difference least squares, 12 evaluations. Then td, γ are refit with the stiffness held. Fit ~60–90 s (sim calls) |
| J0 | `Fit.j0 = J0_nom / c_acc − Jr`, with Jr the load inertia the ceilings meet: `servo.effective` = the Rayleigh quotient of the host's load matrix (M less the armature through η·N²) over the crank steps the stream sent (the diagonal is wrong: six legs move together and share the plate; it gave J0 0.67× when truth was 1.0×, the quotient 1.03×). J0 and Kt are not separable without a current read: J0 here is "the rotor inertia under the bench's torque curve", the quantity the sim takes (`j0`) |
| Safety | **dry runs first**: `excite(t, scale)` with scale 0.25 then 0.4 (they do not reach the ceilings: delay and gains only; the simulated drive peaks at 1031 RPM at 0.25 and 1595 RPM at 0.5, over the gate, so the ladder stops at 0.4), check the log's peak motor speed ≤ 1500 RPM and no 0x9D/0x3E flag before the next; only then scale 1. The full stream's heave 8 mm / roll 3° squares are the most violent move the host makes at home; hand on the supply, plate level (§2 first), 0x9D at 129° motor |
| Sets | `Plant(servo={kp, kv, td…})`, `j0` (`plant/whatif.py set_j0`), the ceiling tables' scales (`hw/servo.py`), per leg td. The plant's td is the drive's own (F5 → the shaft starts): the fitted td less `ident/sim.py chain_delay`, what the simulated machine's G474 and buses add between a host tick and the F5 acting (the wait for the leg's F5 slot, the F5 held to the next: 2.94 ms measured 12-01, the fit's td 3.68 ms for the 0.82 ms drive); the calibration keeps both (`td`, `td_fit`) |
| Accept (sim, hidden truth, 7 drives: nominal, J0 ×1.6, ×1.3, ×0.7, kv ×0.8, kp ×1.25, slow = kp ×0.7 / kv ×0.7 / td +2 ms / J0 ×1.5; `tests/test_ident_servo.py`, joint fit with the tap; the validation's second tap stays out of it) | **J0 within 7 % of nominal** (measured misses 0.035–0.047: 1.035 for 1.0, 1.64 for 1.6, **1.339 for 1.3**, 0.747 for 0.7, 1.54 for 1.5), **td leg mean within 0.15 ms** (misses ≤ 0.10 ms, always low: the legs differ by ±0.1 ms because each drive's tick phase differs: physical, kept per leg), **kp and kv each within 8 %** (kp −1.5…−4.6 %, kv −0.2…+3.1 %), **the stiffness kp·kv within 5 %** (−0.2…−2.3 %). Without the tap (`fit` alone, two stages): kp −5…−10 %, kv within 7 %, J0 within 4 % with J0 ×1.3 not distinguishable from the kp bias |
| **Limits** | kp reads 5–10 % low and td 0.1 ms low together (they trade: a later start, a stiffer loop): fitted as a set they reproduce the response (§6 passes on all six drives), alone they are biased: **use (kp, kv, td, c_acc, c_brk) as one set.** J0 and kv are invisible to the §6 suite's scripts (kv ×0.4–×2.5 and J0 ×1.3 move no metric): the tap (§6) is both their identification input and, at a different point and size, their independent check |
| Real machine | the same log carries three things the sim assumes without data, **not extracted yet**: back-drive friction (the per-leg gravity/friction term γ; the sim has 0), the belt's compliance (the small squares' ring frequency) and the supply's sag at peak torque (c_acc/c_brk) |

## 4. Camera: latency, noise, intrinsics

| | Latency | Noise | Intrinsics |
|---|---|---|---|
| Measured | exposure → host (s) | marker/ball pixel scatter at rest (px) | focal length, principal point, board orientation, the acrylic |
| How | `ident/latency.py`: plate moved by a 2.3/1.7/1.1 Hz multisine (6° roll, 5° pitch, 4° yaw, ~15 mm/s), markers seen; scan τ so the pixels at arrival match the encoder-driven prediction at arrival − τ (offset per marker removed), parabola through the minimum. 5 s | `ident/camera.py noise_px` on a still plate, 50 frames | pixels vs the encoder-driven prediction at ≥ 10 poses (`host/cal/extrinsics.py`): f, cx, cy. The model (`hw/camera.py`) is the rig's pinhole + two acrylic slabs |
| Safety | small amplitudes | none | none |
| Sets | `CameraSpec.latency` | `CameraSpec.noise_px`, `noise_d_px` | `rig.json camera` (`twin/camera.py SPEC`) |
| Accept | **τ ≤ 30 ms (H7): if the measured τ̂ is above it, stop and report.** sim: **|τ̂ − τ| ≤ 0.03 ms** for τ = 12, 31, 58 ms (frame = 8.3 ms); real: repeat gives ± 0.5 ms | rms within 10 % of the repeat | residual rms ≤ 0.3 px |

Latency sd from the fit is 0.04 ms (467 frames, 0.5 px rms); real USB jitter will dominate: use the spread of 3 repeats, not this sd. **[open]** The camera's image +x vs world +X (board orientation) and 102° diagonal vs horizontal: the intrinsics fit must decide the second (f and the aspect), the first is the user's mounting call and shows up as a 90° rotation of the marker response in `legmap`.

### 4.0 The real camera's frames and H7 (`vision/`, docs/hardware/camera.md "視覺管線")

The frames reach the host as `hw.camera.Frame` from `vision.sensor.VisionSensor` (`host/server.py --camera usb:0`; `video:<file>` replays a recording on the same path; `sim`, the default, is the unchanged simulated sensor). **Nothing here has touched hardware**; the detector's accuracy is against the model's own synthetic frames (pixel rms 0.06–0.18 px against the 0.6 px the filters assume; d_px −1 px biased until a bench measurement sets `edge_bias`).

**H7 by an LED, `uv run python -m ident.camlatency flash --camera usb:0 --serial <device> [--n 40]`** (the §4 shake method stays: `ident/latency.py` on dossiers, repeats give the spread). An LED in the camera's view is switched at random times against the frame clock; the first frame lit by more than half is found; **τ̂ = median(frame arrival − switch) − Tf/2** (exposure middle → the frame at the host after decode and detection, what the filters get; Tf/2 is the mean wait of a uniformly phased exposure), and the same for the driver stamp (the stamp lag, `--stamp-lag`). Spread = the median's standard error over n flashes and the flasher's declared delay (`delay`, `delay_sd`: ~1 ms for a native-USB LED board; **a screen is no flasher**: 30–60 ms of unmeasured delay, and the headless OpenCV has no window). Verdict: τ̂ > 30 ms → **STOP** (exit 2; reported, nothing compensated, no latency is written anywhere), τ̂ + 2σ > 30 ms → MARGINAL (3), else PASS (0). Check without hardware (`--selftest`: a software camera and LED of known τ, wall-paced; the pipeline's own overhead, the source's sleep granularity and ~1 ms of detection, is part of what a real run measures too): true 12 ms → **15.3 ± 0.6 ms** PASS, true 36 ms → **37.5 ± 0.5 ms** STOP (exit 2); stamp lag 0.5 / −0.9 ms. On a machine at load 160 the per-flash scatter was 24 ms (stalled threads) and the median still lands near the truth but the spread is meaningless: **measure on a quiet host**. `tests/test_vision_latency.py` pins the estimator against drawn flashes (τ = 12–58 ms within ±1 ms, outlier frames, flasher delay, the STOP gate).

### 4.1 Camera extrinsics: where the ball camera is (needs ≪ 2 mm)

Balance's sensitivity sweep (`cam_mm`): a camera 2 mm off leaves 2 of 400 trials unsettled (p90 +0.33 s), 5 mm leaves 241 of 400. The CAD places a camera to a few mm and a few tenths of a degree at best, so the camera is **resected** from the plate's own marker pattern at known places (`host/cal/extrinsics.py`): the pixels the target shows at, against where a camera at (eye + δ, axes turned by ρ, f·(1 + ε)) would show it; Gauss–Newton with a finite-difference Jacobian, covariance from the Jacobian. The result is judged by what the host does with it, not by the parameters (the eye and a turn of the camera trade): `plate_error` is how far off the plate-plane point the estimated camera reads from the pixel of a point the true camera sees (grid ±100 mm, at plate level and at ball height).

| | Under-plate (ball) camera |
|---|---|
| Target | the plate's own marker pattern (`host/cal/marker.py`, §2's rows), no new hardware |
| Where the plate stands | `calibrate.CAM_POSES`: **24 distinct poses** (`HOME`, the 7 `BASES`, the 4 other `TESTS`, 12 `SPREAD` poses: a 12-run Plackett–Burman design over x, y ±17.5 mm, z 7.5 ± 19, tilt ±4.2°, yaw ±10.5° home-relative, 0.7 of the box: at the full box one corner leaves the certified space; all 24 are certified, pinned in `tests/test_ident_sim.py`); 1 s move + 1.5 s hold each ≈ 60 s. The plate's pose is the *host's setpoint after the zero calibration* (0.05 mm / 0.008° rms, max 0.13 mm / 0.025°, §2), so no second camera is needed; that pose error (random per pose) limits the fit and averages down with the number of poses: 8 poses up to 0.33 mm, 12 up to 0.22, 24 **up to 0.12** (below). Real machine: level at home, still; a still frame averaged over ≥ 50 frames |
| Solves | 9: eye (3), turn (3), focal scale, **principal point (2)**: left unfitted, a 5 px offset costs 0.45 mm and 10 px 0.6–0.85 mm on the plate plane (the eye absorbs it), so it is fitted |
| Real-machine data | the §2 holds already record the marker pixels (`hold_markers`: the mean over the last 0.5 × hold of each) |
| Accept (sim, hidden offsets) | hidden offsets of the eye (σ 1.7 mm per axis), turn (σ 0.6°), f 0.3 %, **principal point 0–10 px**, pixels 0.03 px (a hold's mean), plate pose 0.1 mm / 0.01° random per pose; 6 draws, 24 poses: plate-plane rms **0.07 mm mean, ≤ 0.115 worst at plate level, ≤ 0.125 mm at ball height 80 mm** (8 poses: up to 0.33 / 0.21 mm), turn error ≤ 0.06°, from 0.6–10 mm before. With a perfectly known pose (the end-to-end sim test) 0.03 mm |
| Pinned | `tests/test_ident_extrinsics.py` (hidden offsets; pixel-level with noise, and end to end on the simulated machine: `World.cam` hides the marker camera's offset, the host takes the plate through the holds, the fit comes back) |

**What limits it on the real machine.** (1) The pose the plate stands at is only as good as §2's zero calibration; its 0.07 mm adds ≈ 0.3 px, the fit residual to expect is 0.3–0.6 px, not the sim's 0.06. (2) The principal point and f are fitted; lens distortion is not modelled (§8 #9). (3) The acrylic slabs' index and thickness are the rig's; a wrong one looks like a shifted eye and is absorbed in the same way. **Check on the real machine:** the residual per marker, and the plate-plane error between two fits from different pose subsets (should be < 0.3 mm); if it is not, the model (not the data) is missing something.

### 4.2 Geometric identification: zeros, backlash, the lens and the board from encoder ↔ vision stills (12-01)

**Why, the error model, the models tried, the numbers: [`geometric-identification.md`](geometric-identification.md)** (the research's one record; raw data `bench/results/2026-12-01-geomid/`). In short: crank error = zero + backlash + residual + vision noise (0.03°); the zero and the backlash are one number per leg each; the residual grows with the distance from home, so the model is accepted by region. The legs stay at CAD: fitting their 66 deviations moved the joints 12–19 mm off CAD to absorb the backlash (fake precision, outside the motion space's certificate).

**Model** (sources decoupled from the core: a plate-pose source is a module with parameter blocks, `host/sense/`; vision now, plate IMUs and manual references later).

| Block | Where | Refit when |
|---|---|---|
| lens (9: fx fy cx cy k1 k2 p1 p2 k3) | `host/sense/lens.py` | the lens or camera is changed |
| camera (6: eye mm, turn deg) | `host/sense/board.py` | the camera is remounted (otherwise permanent: the world anchor, it also settles the board's 3-fold twin) |
| map (3 per corner, mm) | `host/sense/board.py` | a new print of the board |
| place (x, y mm, yaw deg) | `host/sense/board.py` | the board is put down again (a few stills) |
| target (squares, square, marker, surface, dictionary) | `vision/target.py` | config, not fitted |
| zero (1 per leg) | `host/cal/geomsolve.py` block `zero`, stored in `mech.legs`' z | a drive is remounted or re-zeroed |
| backlash β (1 per leg) | `kin/lash.py`, `mech.lash` | a gearbox is rebuilt |
| legs' geometry (66: pivot, axis tilt, crank, rod, plate joint) | `kin/mech.py` | held at CAD (the block stays for a rebuilt mechanism) |
| imu: level (2), mount (3 each), bias (3 each) | `host/sense/imu.py` | the IMUs are fitted (no hardware yet: sim-tested, `tests/test_sense_imu.py`) |

Core: `host/cal/geomsolve.py` (robust sparse bundle adjustment: still poses and the free blocks; pixel factors, the crank factor IK(pose) − q at 0.05°, a prior per entry; soft_l1). The identified IK reads encoder angles: `kin/mech.py` `identified` (the one builder) turns each crank's basis by its zero and wraps the legs in `kin/lash.py` `LashIK` (encoder = crank − β/2·tanh(load/2)). Identifiability in sim (`tests/test_geomid.py`) and the REAL pilot's pixel error: [`geometric-identification.md`](geometric-identification.md) §1, §5.

**Record** (`host/analysis/geomrec.py`, a hub client: every move is the hub's certified Go, every still the free verb `cal.vision.still`). Random poses in the box that the stored model sees ≥ 70 corners of (no tour: a tour correlates pose with path), none with a leg's load within 4 of its side's change, and ≥ 6 per leg with that leg's load on its other side than at home (a backlash is told from a zero only from both sides). Each pose is approached with every crank 2° below it first. Home is every 8th still. 40 train + 16 test; a pose the space refuses is skipped. `--rho R` records a region instead: each pose at a uniform share of R of the box's half widths from home, no reversed loads asked (the full box's records tell the backlash). `stills.jsonl` grows one line per still, so it can be fitted mid-run.

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.geomrec record NAME [--hub real] [--train 40] [--test 16] [--seed 1] [--rho R] [--plan]
    uv run python -m host.cal.geomfit geom <board dir>/geom/NAME [--no-write]      (or calrun.fit geom NAME)

**Fit, scorecard, accept** (`host/cal/geomfit.py`). First the camera is anchored to the store's mechanism (`host/cal/geomanchor.py`: re-fitted on the camera's plate pose less the encoders' FK). The homing owns the zeros, and the camera follows them, because random stills cannot tell a camera offset from the zeros' common mode (the store's camera, fitted with rods 0.5–9.3 mm off CAD, put the zeros 8.6 mm off a ruler: [geometric-identification §8](geometric-identification.md#8-零點的共模相機分不出尺量得出根因在相機的錨點)). Then train and home are fitted (the vision blocks, zero, backlash ≥ 0); test is judged by the camera-implied crank error that a consumer would see. The scorecard (`budget` over `views`, in `geomfit.held_out`): crank error (deg), crank-tip displacement (mm), plate pose error (mm, deg), each p50 / p95 / max; per leg the rms, zero, β and `lash_seen` (train stills with the load reversed). The region cards (`region`, in `geomfit.region`): the same card on the test stills within ρ ∈ {0.25, 0.5, 0.75, 1} of home (`spread`: the largest axis's share of the box's half widths) with every leg's |load| ≥ 6. **Accepted** when some region's held-out crank tip p95 is within the error ball (`space/error.py` ERR e, 1.5 mm: what the motion space is certified for) on ≥ 6 stills (the largest such ρ is the region), every β within [0, 5°], and every β seen from its other side in ≥ 2 train stills. The store's `sense`, `mech` and `geomfit` sections (actor `ident:geom`, `host/cal/geomstore.py`) are written only when the fit is accepted and every record has ended. Any other fit leaves `fit.json` in the last record's directory and nothing else. Consumers read the sections only when `geomfit.accepted`; outside the region the model is still the host's, its error the full box's card, and Vision Follow corrects it.

**Apply** (`host/rules/applied.py` `geom`). A hub applies the accepted identification when its session opens (`host/session/host.py` `use_ik`): the host's IK and FK are the zeroed legs, and **the backlash is part of the trim's target** (`_trim_target`: the calibrated zero error plus β/2·tanh(load/2) at the setpoint), ramped at `host/rules/level.py`'s rate within the trim's share of the acceleration cap. Driven through the IK instead, crossing the band at a fast move's pace would ask ~2500 of the 5000 deg/s² cap, and at speed the static load is not the drive's. So the compensation is exact at rest and lags in fast motion; Vision Follow corrects the rest from the camera. The vision judge (Follow, Measure, the skip watch) gets the same legs, backlash included, with each still (`host/camera/visionwork.py` `applied_geom`). A fit accepted later takes effect at the hub's next start. SIM is the identified machine too, from the same file: `uv run python -m host.emu.geomsim export` writes REAL's accepted fit to `identified.json` (`core/paths.identified_path()`), and the emulator and the SIM hub's host both read it (`host/emu/geomsim.py`; `--geometry cad` on the emulator is CAD). The plant lays the legs out from it (`plant/identified.py` `overlay`, `Plant(mech=)`: zeros in `z`) and its drives carry the backlash (`Plant(lash=)`): each encoder reads its crank less the offset at the plate's pose (`Plant._sync_backlash`), and the drive's servo tracks that encoder. Two approximations: the offset is taken once per batch of plant steps (the plate moves little within one), and the dead band's hysteresis is not modelled (a crank reversing its side moves at the servo's rate, not through the gap). A pose with no load to rest on (`LashIK.offset` raises) holds the last offset. A file fitted against another `rig.json` is refused (stamp `host/link/calgeom.py` `geom_of`). `cad` (`geomfit.py` `cad_dev`) stays 0 with the legs at CAD (a zero and a backlash move no joint).

## 5. Ball: restitution and friction (not measured)

No bring-up step measures the ball. `hw/ball.py` carries literature values (golf: μ 0.18, e_x 0.1, Cross, Am. J. Phys. 70, 1093 (2002)); the Balance sim depends on them only through the bounce-on-release and the rolling. The fit that once produced them (the angled-drop map) is not built, and its consumers are gone. Until a measurement exists they stay wide priors in §7; the impact's tangential model is `plant/impact.py` (Routh–Coulomb + e_x, `docs/simulation.md`). **[open]** A ball-on-plate measurement is needed only if the ball's sim parameters prove to matter to the Balance margins (§7 sensitivity: the ball rows are not in the current sweep).

## 6. Sim-vs-real validation suite

**One command**, on the sim today and on the machine the day it exists:

```
sh tools/lane.sh 8 uv run python -m ident.validate --selftest [--case kp1.25]   # a simulated machine with a hidden drive stands in
uv run python -m ident.validate --real DIR                                      # DIR = the real machine's dossier
```

*Dossier* (`ident/dossier.py`; the same files from the real machine's `Recorder().attach(host, machine)` and from the sim, `ident/record.py`): `cal.json` (§2's `Cal`), `servo.npz` (the §3 stream), `latency.npz` (§4), `script_<name>.npz` for `heave, tilt, sway, fast` (`host/session/scripts.py`) and `ring` (`suite.EXTRA`: small square waves, every edge a step), `balance_<name>.npz` for the Balance cases `offset` (ball let go at (60, −40) mm), `offset2` (−40, 30), `level` (centred) with the host's own ball estimate as `pos`.

*What it does:* (1) `analyse`: §3's fit and §4's latency from the dossier → kp, kv, td, J0, τ; (2) `refit_world` (`ident/validate.py`): the simulated machine those numbers describe (no zero error: the host trims it away with `cal.json`); (3) `record` runs that sim through the same scripts and Balance cases; (4) `suite.compare` per metric against `suite.TOL`; (5) a table, `report.json`, exit status 1 on any miss, and for each miss the step it points at (`validate.POINTS_AT`). Per script (after the `LEAD` move home, not the host's take-over): crank tracking error (rms, max, after the fitted td), the encoders' peak speed, the plate's pose error against the setpoint from the markers. Per Balance case: `settle`, `max_r`, `final_rms`, `peak_tilt` (`evals/scenarios.py metrics`, on the estimate: the real machine has no truth). Tolerance = max(relative, floor): crank rms 25 % / 0.02°, crank max 30 % / 0.05°, peak speed 15 % / 0.2, plate 30 % / 0.15 mm or 0.03°, settle 30 % / 0.15 s, final rms 30 % / 0.3 mm, peak tilt 20 % / 0.3°, max_r 25 % / 3 mm (`suite.TOL`). **On the real machine add the repeat spread of the machine itself** (run each case 3×; a tolerance below 3σ of its own repeat is not a test).

**Sensitivity of the suite itself** (sim, hidden drive kp ×1.25; the refit drive perturbed one parameter at a time, 6 scripts + 3 Balance cases): kp ×0.7 fails 7 metrics, kp ×1.4 fails 1, td +1.5 ms fails 10 (crank error, then plate error), **kv ×0.4 and ×2.5 fail none, J0 ×1.3 fails none**. The suite therefore guards kp, td and the delay-like part of the drive; it cannot see kv or J0 ±30 %. Those two are held to the parameter tolerances of §3 instead (kv within 7 %, J0 within 4 %, the stiffness kp·kv within 6 % in the sim), because they set the drive's stiffness and damping against a hammer (`docs/impulse-singularity.md`: stiffness k = N²η·J0·KP·KV, damping ∝ KV) and the saturation of fast moves. **The tap closes that gap** (below). It is an identification input of §3's `fit_joint` *and* a hold-out of the suite: `tap` (centre, 0.2 N·s) is in the fit, `tap2` (25, −15 mm off the centre, 0.12 N·s: `dossier.HOLDOUT`) is not, and `measure` compares its misfit (`ident/tapfit.py` `mismatch`) between the machine and the refit sim against `suite.TOL` — no single (f, σ) is compared (the modes' shares move with the drive, a single-mode fit scatters 3–4 %), the metric is the six legs' reads of `tap2` against **the refit sim's own waveform** of that tap (`tapfit.mismatch`: residual rms / signal rms, each leg its own amplitude, the shift solved out), `suite.TOL` floor **0.03**. *Sensitivity* (sim, hidden drive kp ×1.25 refit, the refit drive then perturbed one parameter at a time; hold-out misfit, the unperturbed refit gives **0.014**): **kv ×0.8 → 0.135, kv ×1.25 → 0.098, kp ×0.9 → 0.076, kp ×1.1 → 0.058** (all FAIL, the suite's scripts catch none of the kv cases), **J0 ×1.3 → 0.036** (FAIL, but only just: 0.032 above the nominal against the 0.03 floor — the hold-out sees J0 weakly, so J0 is the **fit's** job and its check is the J0 row of §3), td +1 ms → 0.014 (the tap does not see td; the scripts do: 7 crank metrics FAIL). On the real machine the floor 0.03 is the sim's: use max(0.03, 3× the spread of three repeats' misfits).

**Tap procedure on the real machine** (3 min, no ball):

1. Plate level, ball off, supply on, the host `Recorder` on (§3's logger; `0x9D` at 129°). The host moves home (1.5 s) and **holds still ≥ 0.8 s** — the baseline is read from 0.3–0.8 s after the move, so nobody touches the plate in it.
2. **Tap straight down** at the plate's centre (±5 mm) with a soft mallet or a fingertip: one hit, no follow-through, no resting on it. Target impulse about 0.1–0.2 N·s (the sim's tap is 0.2 N·s in 2 ms ≈ 100 N peak; **not measured** — the size does not matter to the fit, each leg has its own amplitude, but it must be large enough: the first read must stand ≥ 6 noise SDs (≥ 1 encoder count) off the baseline (`ident/tap.py` `SIGMAS`), and small enough that no crank moves more than ~0.3°; the vertical limits of the belts and gearbox are unmeasured, so start soft and double). Record ≥ 1 s after the hit.
3. Repeat **3×** at the centre (the fit's input: fit each, report the spread — the repeatability of the tap, measured once on the hardware) and **3×** at the off-centre point (the hold-out).
4. `dossier`: `tap.npz`, `tap2.npz` (the repeats' best by SNR, or all three fit and the median).

Checks that the tap itself is sound: the six legs ring together (the same waveform at per-leg amplitudes; `misfit` ≤ 0.2 of the best fit), the frequency of the centre tap and the off-centre tap agree within 3 % (if not, the plate is touching something), and two repeats' fitted (kp, kv, J0) agree within the §3 tolerances.

**Selftest results** (hidden drives, `--selftest --case`, the joint servo+tap fit, hold-out `tap2` at 0.03; calibrating with the 14-hold `PLAN`, a seed per hold): six hidden drives (mix = kp ×0.85, td +0.7 ms, J0 ×1.3; kp ×1.25; kv ×0.8; J0 ×1.6; J0 ×0.7; slow = kp ×0.7, kv ×0.7, td +2 ms, J0 ×1.5), each with a hidden zero error (sd 0.02 rad) and a 25 ms camera: **all six PASS, every metric of all 5 scripts, 3 Balance cases and the hold-out tap inside `suite.TOL`**; latency recovered to 24.96 ms in each, J0 1.31 (for 1.3) / 1.64 (for 1.6) / 0.75 (for 0.7) / 1.54 (for 1.5) / 1.04 (for 1.0), kv 395 (for 389) / 315 (for 311) / 276 (for 272) / 400 (for 389) / 389 / 401; hold-out misfit 0.006–0.018 (sim itself 0.002–0.007).

## 7. Randomization spec for RL: the uncertainty left after calibration

What RL may assume it does not know after steps 1–6, per parameter: the **1σ left after calibration** is the range to randomize over (sample N(0, σ) truncated at 2σ; for a bias-like parameter the sim sets the identified value as the centre). "Measured" rows come from the runs above (sim, hidden truth); **[assumed]** rows are not measured by anything built: they keep a wide prior until the procedure named is done on the machine, then narrow to what it gives.

| Parameter (sim name) | Centre | 1σ after calibration | Source of the σ | Matters to |
|---|---|---|---|---|
| Encoder zero error z, 6 cranks (`CMachine.zero`) | `Cal.zero` | per crank **0.057° rms in the sim driver (max 0.14°) with the 14-hold plan; plan 0.14° rms** for the real machine (model with a 0.03° dead-band bias per base; 0.099° without; 7 holds 0.23°, 5 holds 0.36°); plate pose then ≤ 0.13 mm / 0.025° over the test poses (driver, max), `Cal.cov` is 2–3× conservative on that: sample from `Cal.cov` | §2 | `zero`, `z`, level: the largest single loss to Balance's standing error |
| Home tilt after calibration | 0 | ≤ 0.015° (measured, golf, 4 draws) | §2 | Balance |
| Dead band of the rolling friction (`level.FLOOR`) | 0.03° **[assumed]** | ±0.03° until a tilt ladder on the real plate | §2 | the level's floor |
| Camera latency (`CameraSpec.latency`) | fitted | sim **0.03 ms**; real ±0.5 ms (3 repeats) | §4 | `t_ms`, `lat` |
| Camera noise (`noise_px`, `noise_d_px`) | fitted | ±10 % | §4 | `cam_mm`, Balance's filter |
| Camera extrinsics, ball camera (`rig.json camera`) | fitted | plate-plane position **0.07 mm mean, ≤ 0.125 mm worst** (24 poses, principal point fitted, plate-pose noise 0.1 mm / 0.01° included; 0.03 mm with a perfectly known pose), turn **≤ 0.06°**; **0.2 mm / 0.1°** assumed on the real machine (lens-model error and the pose floor) until the residual and the subset check of §4.1 say otherwise | §4.1 | `cam_mm` (needs ≪ 2 mm), `cam_deg` |
| Camera intrinsics, principal point and f | fitted with the extrinsics | principal point ±2 px (fit), f 0.1 %; distortion not modelled | §4.1 | parallax of a ball at height |
| Drive delay td, per leg (`servo.td`) | fitted per leg | **0.15 ms** on the mean (measured ≤ 0.11 ms, low); legs ±0.1 ms about it (tick phase, physical) | §3 | tracking |
| kp, kv (`servo.kp`, `servo.kv`) | fitted set (joint with the tap) | **kp ±5 % (misses to −4.6 %: centre on the fit), kv ±4 % (to +3.1 %), stiffness kp·kv ±3 % (to −2.3 %)**; sample as one set with c_acc, c_brk. Without the tap: kp −5…−10 %, kv ±7 %, stiffness ±6 % | §3 | tracking, the hammer response |
| Rotor inertia J0 (`j0`) | `Fit.j0` (joint with the tap) | **±5 %** of nominal (misses to 4.7 % incl. J0 ×1.3 → 1.339; test bound 7 %) | §3 | `j0`, saturation |
| Torque ceilings c_acc, c_brk | fitted | ±8 % (they carry J0's error) | §3 | saturation |
| Ball restitution e, friction μ, slip λ (`hw/ball.py`, `plant/impact.py`) | literature | **not measured**: wide prior; μ is unidentifiable in the strike regime of a bounce (contacts stick) | §5 | the release and the bounce |
| Plate mass / inertia **[assumed]** | CAD | ±10 % until weighed; weigh the moving plate + camera + cover once (kitchen scale, ±1 g → ±0.2 %) | before §3 | J0-like torque scale, Jr |
| Back-drive friction per crank **[assumed]** | 0 (sim) | 0–0.15 N·m (0.146 N·m is gravity at home) until the power-off test (§1.1 measure (i)); the answer also sets whether homing option A holds | §1.1, §3 | safety, the landing |
| Belt compliance, gear efficiency **[assumed]** | CAD / 0.9 | wide until §3's log is mined for them | §3 | bandwidth, torque |

**Check against the Balance tolerance list** (disturbance session, paired Monte Carlo, 400 trials; tolerated = nothing newly unsettled, median ≤ +0.05 s, p90 ≤ +0.10 s):

| Balance tolerates / needs | Edge | §7 / bring-up delivers | Margin |
|---|---|---|---|
| Camera position | 1 mm ok, 2 mm not; identify ≤ 0.5 mm | ≤ 0.125 mm sim worst; 0.2 mm assumed on the machine (§4.1) | 2.5× |
| Camera angle | 0.25° ok, 0.5° not; identify ≤ 0.12° | ≤ 0.06° sim; 0.1° assumed | 1.2× (**the thin one**: acrylic index lands here; the principal point is now fitted) |
| Exposure stamp offset (camera-to-host) | −10 ms ok, +10 ms not (+25 ms: 15/400 unsettled); know it to ≤ ±3 ms, err early | latency estimate (§4) ±0.03 ms sim, ±0.5 ms real (3 repeats) | 6× |
| Plate level / encoder zero | 2° ok, 3° not; aim ±1° | home tilt ≤ 0.015°, plate pose 0.07 mm / 0.009° rms (§2) | > 60× |
| kp, kv ×0.7–1.3; td 2–4 ms; J0 ×0.5–2; ball k ±15 %, mass ±20 % | all tolerated | kp ±5 %, kv ±4 %, td 0.15 ms, J0 ±5 %; ball rows above | > 5× |
| Camera noise | 0.2–1.0 px fine; 1–2 px: 959/1000; 2–4 px breaks the 5 mm settle test | `noise_px` measured to ±10 % (§4), but it is the camera's own: not a calibration lever | measure it first on the real camera; if > 1 px, the hardware or lighting, not bring-up, is what has to change |
| Latency 40–80 ms | fine | fitted | — |

**Rules for the RL range.** (1) Draw z from `Cal.cov` rather than a scalar: it is correlated (a few combinations of the six cranks are what the holds cannot see). (2) Everything marked fitted is a *set* from one log (§3): draw the set's scale factor, not each member independently. (3) Narrow a row only by a measurement in this file; a tolerance tighter than the row's σ overrides the 2σ range, and then the procedure above is what has to deliver it: the margin between the two is the number to look at.

## 8. Open items for the user

| # | Open | Why it is not decided here |
|---|---|---|
| 1 | CAN address ↔ leg and the sign of +q | Wiring; the detector (`ident/legmap.py`) reports, the user signs off |
| 2 | Camera board orientation (4:3 long edge) and 102° diagonal vs horizontal | Mounting is the user's; the intrinsics fit (§4) decides the second |
| 3 | Marker pattern layout for pose rows (§2) | A printed pattern; 5 points over ≥ 60 mm with a non-symmetric arrangement works in the sim |
| 4 | The real rolling dead band (`level.FLOOR`, 0.03° assumed) | Needs the ball on the real plate: a tilt ladder of 0.05–0.2° |
| 5 | The camera's extrinsics (eye, axes, f) into `hw/camera.py` | Fitted in §4.1 (`host/cal/extrinsics.py`), applied by the user once the real residual is seen |
| 6 | Real values for: back-drive, friction, belt compliance, plate mass | No hardware data; placeholders in `simulation.md` stay randomized (§7) |
| 7 | Task workspace size and centre (±25 mm, ±15°, ±20°) | Decides which bases are inside it: `PLAN` uses ±30 mm, yaw ±20°, certified in today's motion space (the order of `PLAN` is in `host/cal/calibrate.py`; regenerate it if the space changes) |
| 8 | The camera's lens distortion and the acrylic's index/thickness | §4.1 fits the principal point and f but assumes the rig's distortion-free pinhole + slabs; a mismatch lands in the eye and the turn (the angle margin of §7) |

## 9. Hardware requirements that fell out of phase 1 (for assembly)

| # | Requirement | Why / number | Source | Decision |
|---|---|---|---|---|
| H2 | **Extrinsics for the ball camera, once, rigid afterwards** (§4.1): the printed marker pattern on the plate (the same one §2 and homing option C use) | the ball camera must be known to ≪ 2 mm / 0.5° (Balance: 2 mm and 0.5° already leave trials unsettled; working aims 0.5 mm / 0.1°). The resection delivers ≤ 0.13 mm / 0.06° in the sim (24 poses, principal point fitted); the real floor is the plate pose from §2 and the lens model | §4.1, §7 | none beyond the pattern |
| H3 | **Camera mount stiff enough to keep the extrinsics.** Budget: aim 0.1 mm / 0.1° → keep a calibrated camera within **0.1 mm and 0.02°** (0.02° at a 300 mm lever is 0.1 mm) between calibration and use, including under the plate's peak accelerations and cable pull. Under-plate (ball) camera: bolted to the frame, no flex path to the cover, cover and lens locked (a wrong acrylic index looks like an eye shift and is absorbed in the angle, the thin margin of §7) | 0.5° / 2 mm is the failure edge, so the stability margin has to be several × inside it. Check on the machine: re-run §4.1 before and after a hard run; the fitted eye must move < 0.1 mm, the angle < 0.02° | Balance's tolerance list, §7 | the user: mount design |
| H4 | **Homing: no new hardware for A + C** (land on the blocks, confirm with the camera's marker pose); limit switches (D) or an absolute sensor per crank (E) only if C proves unusable on the real camera. The blocks are the only place the plate may rest: their repeatability sets A's margin (window ±11° of crank, expected ≪ 1°) | encoder is one motor turn, the crank 1/16 of it: a boot knows each crank mod 22.5°; a wrong turn moves the plate 11–17 mm | §1.1 | the user: block design, D/E |
| H5 | **The power-off back-drive test**, first thing on the hardware (§1.1 measure (i)–(ii)): home, drives disabled, read `0x35` on all six cranks; 10 repeats; does the plate fall to the blocks (spread ≪ 11°, expected < 1°)? if not, how far does it creep in an hour? Also gives the back-drive friction per crank (the sim has 0; gravity at home is 0.146 N·m, prior 0–0.15 N·m) | decides homing A vs B, the safety of a power cut, and a sim parameter | §1.1, §7 | the user: run it |
| H6 | **Soft mallet or a fingertip** for the tap (§6), plate level and ball off, a hand on the supply during the §3 stream, `0x9D` at 129° | the tap pins kp·kv and J0 and checks them; the vertical limits of belts and gearbox are unmeasured | §3, §6 | the user |
| H7 | **Camera exposure → host latency ≤ 30 ms** (the gate of §4 and `ident.camlatency`; Balance tolerates 40–80 ms in the sweep, so the gate is the safety margin, not a Balance requirement). A property of the bought camera and its pipeline (sensor mode, MJPEG vs raw, driver buffers, USB), not of calibration | bring-up *measures* it, it cannot lower it: `ident.validate` (`--real DIR`) reports `tau` from the §4 shake, 5 s, ±0.5 ms. **If τ̂ > 30 ms: stop and report it; do not tune around it** (no filter lead, no host-side compensation beyond the identified τ the models already use): the choice of camera or mode is the user's | §4 | the user: camera choice |
