# Bring-up and identification: first power-on to a calibrated machine

> What a new or rebuilt machine needs before Balance, in order (§1.2), and what each number means. The estimators read **logs** (`host/tapes/runlog.py` `Run`: what the host sent, what the encoders read, what the camera saw) and so run the same on the simulated machine and on the real one. Each was validated against a hidden truth injected into the sim (the `tests/test_ident_*` files); the numbers below are those runs. What is ASSUMED until the real machine says is marked **[assumed]**. Hardware choices that are the user's (CAN address ↔ leg, camera board orientation) are **[open]** and stay open.
>
> Scope: Balance only (the `trial` flag in `host/contract/modereg.py` MODES).

## 0. Rules for every step

| Rule | Why |
|---|---|
| Record everything: `Recorder().attach(host, machine)` (works on `Host` for both machines), or a hub's tape; the analysis reads files. A read is a new G474 stamp (`Run` keeps `stamp` and the clock fit's `theta`; `read_t = stamp − theta` moves with every STATUS and is not an identity: 74 % of a real run's ticks looked like reads, 59.5 Hz were); `RunLog.reads` / `intervals_ms` / `stale` / `follow_stalls` and `host/link/reads.py` are the one definition | lessons-from-1.0 E: no thinking from memory, no filtered logs |
| Order matters (§1.2) | each step uses what the one before it wrote |
| Speed: motor ≤ 1500 RPM in the first powered streams (K8 limit cycle; its onset at 24 V is scaled from the bench's supply, not measured), 0x9D set (129° motor, `FW_STALL_ERR` in `fw_cfg.h`) before any F5 stream | servo42d-model §6, §8 |
| First moves are small (±2° crank, 1 s) and the plate is within reach of a hand on the supply | no data yet on back-drive (`simulation.md` placeholder list) |

Output: `calibration.json` (`host/cal/calib.py` file: `legmap`, `sign`, `turns`, `zero`, and the sections the camera and the IMU add). The ball's restitution and friction are not measured by any step (§5).

## 1. CAN, leg mapping, direction, homing — structure, not numbers

Wiring check, no motion (any time the wiring was touched): `uv run python -m host.client cal wiring` (`host/calrun/wiring.py`, CLI only). One line per fact: link, firmware hash, CONFIG crc, fault, encoders still, each drive by ID and leg (silent, qok, tripped, misses/giveups), each bus's TEC/REC (a bus whose drives are all silent is one line), and each leg against the host's last rest (`last_pose.json`, host/safety/lastpose.py, drives off; the continuity check's own comparison, tolerance `REST_TOL_DEG`; only a pose written from a settled rest counts: after a power cut while holding, or with no file, the line says it did not judge, with its reason, and passes as a warning; the plate never lands on blocks here, #373, so no landing is recorded). A failing line names the bus, its pins and the ID. Two drives swapped fail their last-rest lines by ID, or show as motion while the check runs; which drive is which is the motion tier's: `uv run python -m ident.wiring_motion --hub real [--out DIR]` (`ident/wiring_motion.py`). It runs the no-motion check first and refuses to move (exit 2) unless every failing line is one the motion tier resolves (`wiring.resolved_by_motion`: a last-rest line whose drive answers, and `encoders still`; a swap of two IDs fails exactly those, and so does a plate off its blocks or moved by hand: the camera decides which; those lines are carried as warnings. Enabling itself is the hub's gate, as for any client); otherwise it enables (an Enable the hub refuses while the machine stays off, 0.5 s on: exit 2; a refused Enable that left it on, a reply lost while the board took it, is released and fails), moves the plate to one probe pose (`host/cal/legmap_pose.py`, the legmap probe's own bounds) and back, sees it with the marker camera, releases (a state on its way is waited out; from on it stops first, so the cranks come to rest; from stopped or fault it releases directly; off must still read off 0.5 s later: a drive that refuses F3 0 turns the machine back on in fault, and the release is tried again), and checks that each leg's command moves that leg with sign +1 (a swap names both IDs). Exit 0 pass, 1 fail (also a probe cut short, an error or Ctrl-C once enabled, an analysis that fails, or a release not confirmed: a release that raised in the client (a timeout, a closed socket), was refused as moving, or was followed by a fault is tried up to 3 times in all; one the hub refuses otherwise (its rules, the board's refusal, no reply from the board) is not, since it may be asking the person to confirm; that line says to Stop or release from the page). It writes no calibration rev; the energized steps are logged to `DIR/energized.log`. Run it on the hub's own host (felix for the REAL hub): the recorded tape is read from that host's state directory, not over the link.

| | |
|---|---|
| Measured | bus health (TEC/REC = 0; the HEALTH frame's `tec／rec`, controller-g474 §11.2), each drive's address, firmware, 0x35 single-turn angle at the landing pose, which leg an address moves and which way +q turns it |
| How | Bus: lessons-from-1.0 A (no-ack `8C 00 00`, **one unanswered request per drive**, 500 kbit/s, G474 three buses × two drives; `controller-g474.md`). Mapping: the wiring check's motion tier (above) moves the plate to one probe pose with the marker camera on, and names the leg and sign each address drives |
| Safety | one small probe pose and back; ends on any drive state ≠ on |
| Sets | the address → leg table and sign (firmware, **not** the sim: the sim's legs are indexed by the CAD) |
| Accept | every address moves its own leg with sign +1; 0x35 at the stops reproduces to ± 1° crank on a re-boot |
| **[open]** | The CAN address ↔ leg mapping and the direction convention are the user's call. The check reports what the plate did; the user corrects the file (§1.2) |
| Homing | Resolved in §1.1: the boot gives each crank only mod 22.5° (a 16:1 stage on a one-turn encoder); the integer turn comes from the landing pose and a camera cross-check, the continuous zero error from §2 |

### 1.1 Homing: which motor turn each crank is on

**The problem, in numbers.** The 42D's encoder is one motor turn absolute (14 bit, `0x35 mod 16384`; the multi-turn count is lost at power-off), the crank is 1/16 of it. So a boot knows each crank only **mod 22.5°** (unique within ±11.25°); the encoder's step is 0.0014° of crank, so the fine angle is never the problem. The crank swings −34.3…+34.6° in the task box (4 candidate turns a leg), −140…+85° in the full space (−6.2…+3.8 turns). A wrong turn is not subtle (model kinematics, IK/FK of `kin/crank.py`): one leg off by one turn moves the plate **11–17 mm / 4.5–5.7°** (home 14.8–17.3 mm / 5.3–5.7°; two turns 20–36 mm / 8–11°), and the first move to home swings that crank 22.5°.

**It splits in two.** (a) The integer turn k per leg: needs a *coarse* reference, any crank estimate better than ±11° (use ±5° as the working bar: half the window). (b) The continuous origin z (the encoder zero error): a fixed constant of the build (`0x35` is the physical angle, untouched by `0x92` or clears; belt and gears do not slip), measured once by §2 to ≤ 0.03° and stored in flash (`Cal.zero`). **So homing is only (a); (b) is not repeated at a boot**, which is why the options below can be coarse. Redo §2 (and re-reference k) after anything that can move the belt/crank relation.

| Option | New hardware, cost | Coarse accuracy / residual | Works when | Fails when |
|---|---|---|---|---|
| ~~A. Land on the blocks, read the known window~~ **out: measured 12-05 (E5, e5-1205b), the released gearbox holds the plate, it never lands** (#373) | none beyond the blocks the plate rests on; cost: a procedure (always go home → power down) | the window must hold ±11°; block repeatability expected ≪ 1° **[assumed]** → 10× margin; residual 0 after (b) | clean shutdowns; a power cut that lets the plate fall onto the blocks | back-drive holds the plate up (then it is *not* on the blocks); a leg catches on the way down; a fall that ends > 11° of crank from the reference. **The sim cannot say: its back-drive is 0 (free fall, `simulation.md` placeholders); H5 on the real machine decides** |
| **B. Remember the last pose** (**the design**: the host's last-pose file, `host/safety/lastpose.py` + `continuity.py`, written at ≤ 0.5 Hz while the reads stay continuous and at a clean stop; checked at open and before every Enable) | none | window ±11° around the stored cranks; residual 0 | a gearbox that holds the plate when unpowered (the opposite regime to A) | the plate moved > 11° of crank while off (fell, or was pushed); a flash write lost in the cut |
| **C. Turn counts from the camera at boot** (`host/camera/visionzero.py`: the board → plate pose → IK → round to the encoders' residue) | the marker pattern §2 already wants (printed, ~free), nothing on the drives | sim: right answer for 4 seeds × 9 poses incl. the landing pose, markers in view at all of them (0.3 px noise, z sd 0.02 rad); the margin (distance from a whole turn) reaches 0.16 of a turn, set by the unknown zero error (z sd 0.02 rad = 0.05 turn) not by the camera; it shrinks once §2's z is stored; a plate-pose error of 1 mm is ~0.2°, the window is 11° | any starting pose with the pattern in view (a power cut mid-task included), no motion needed | pattern occluded, camera not up (USB UVC: seconds to enumerate), an unlit pattern; wrong intrinsics/extrinsics large enough to move the estimate by 5° of crank (≈ 10 mm of plate pose): §4 must come first |
| **D. Origin switch or mechanical limit per drive** (the 42D has it: `0x90` homing, IN_1 limit input, mode 0 switch / mode 1 stall at `Hm_ma` current; `docs/hardware/servo42d/08-homing-zeroing.md`) | 6 microswitches/Hall + a flag on each crank (CAD change for the user), or a hard stop per crank; wiring to each drive's IN_1 | switch: ~0.05–0.2° repeat **[assumed]**; stall: 0.2–0.5° **[assumed]** (belt windup at 400 mA × 16); residual after a homing run ≈ that, then (b) | any power-up, no dependence on how the plate came to rest | the homing move itself: 6 cranks driven by turns into the switch with the plate on its feet (~30–40° of crank each, 1 A); stall mode needs a real crank stop, **the joint limits (R1 ±25.66° on one side) are not one and must not be hit** |
| **E. Second absolute sensor on each crank axle** (AS5600/AS5048 magnet, ≥ 6 bit is enough) | 6 sensors + I²C/SPI on the G474 + CAD for 6 magnets/mounts | coarse k is read, any boot, any pose; absolute at all times (no landing procedure at all). Residual 0 after (b) | always | a sensor/magnet fault (it must agree with A–C once: a cross-check, not a single point of trust) |
| F. Keep the count powered (supercap/UPS on the drives) | drive-side power hold-up | exact | only while the hold-up lasts | the count is volatile *in the drive*; the 42D does not keep it across a reset; not an option |

**Decision (12-05, #373, from the measured regime).** B, with C and the IMU as the resolvers, nothing new on the drives:
1. **Why B.** The boot needs each leg's whole turn k, i.e. any crank estimate within the ±11.25° window. E5 measured that a released plate stays where it was: each leg moves only by its backlash (≤ 4.9°, ≤ 0.7° at home) and then holds (creep ≤ 7e-4 °/s). So the last pose the host saw is a coarse reference with ≥ 6° to spare, free and already running. A cannot work in this regime (the plate never lands).
2. **Its failure is detected, not trusted.** The continuity check (`host/safety/lastpose.py`) holds Enable when a leg reads a whole turn away from the file, between two turns, or with no file. B never swings a crank on a wrong k: the worst case is a held Enable.
3. **A hold is resolved by the camera.** The camera (C: `host/camera/visionzero.py`, the board on the plate) gives k; a rezero commit (`host/calrun/rezero.py`) is the one exit from the hold. The plate IMU only detects (`host/calrun/tiltwatch.py`): it never chooses a turn (#958).
4. **D or E only on a measured gap**: a hold the camera cannot resolve (no board in view, no light). The hardware is fixed until then.

**Measure on the real machine (decides A and B):** (i) power-off from home with the drives disabled: does the plate fall to the blocks, and where does each crank end (0x35 read; 10 repeats; the spread must be ≪ 11°, expected < 1°)? (ii) if it does not fall: how far does it creep in an hour (decides B)? (iii) the camera's view of the pattern at the landing pose. Accept: three power cycles from three different starting poses (home, task-box corner, landing) give the same k on all six legs, and A and C agree each time.

**[open] User's call:** whether to add hardware (D or E), and the blocks' design if A is kept (they are the only place the plate may rest; their repeatability is what A's margin rests on). Until then A + C is the plan and costs nothing.

### 1.2 Connecting the host to the G474 (the real link)

**A new or rebuilt machine, in order** (each command says what it refuses and why; `readiness balance` names what is still missing):

1. Hub off. Write `<state>/calibration.json` by hand (the file below): `version` 1, `legmap` and `sign` from the wiring, `turns` and `zero` six zeros.
2. `uv run python -m host.tools.calcli adopt --by NAME`: takes the file in and marks the zeros doubted.
3. `sh tools/fw-flash.sh`: flashes the board and pins its firmware in the file.
4. Start the server on the real link (**3. Connect**), then `cal wiring`: nothing moves (§1).
5. `power enable`, then `uv run python -m ident.wiring_motion --hub real`: names every leg with a wrong address or direction. If one fails: hub off, correct step 1, `adopt` again.
6. `cal lens-record NAME`, then `cal fit …` for the lens and the stickers (§4.2).
7. `cal recalibrate`: whole turns and zeros from the camera (§2, §4.3).
8. `uv run python -m host.analysis.imurec level`: the plate's level; after 7, since new zeros make an older level stale.
9. `uv run python -m ident.camlatency lamp --profile ball --save`: the camera's latency (§4).
10. `readiness balance`, then the ball tests ([workflow](workflow.md#球的測試)).

Another motor, drive or gearbox: also a new fit of the drives' model (§3).

Code: `host/rtclient/machine.py` (`RtMachine`, the daemon-backed machine over a serial/CDC device), `host/link/wire.py` (the byte format, one codec for the host, the emulator and the firmware; `wire.ACTIONS` are the power actions), `host/served/rtrun.py` (the 800 Hz tick, handed to `sp2-daemon`), `host/served/realsession.py` (the real-link `Session` the server owns: connect, power, the safety rules; a library, it has no CLI), `host/served/realcmd.py` and `host/session/powerverb.py` (the served machine's commands), `host/cal/calib.py` (the file below). The served machine is `host/server.py`; its commands are the verb table, driven by `host/client` (sync API + CLI). Design: [architecture.md](architecture.md) "實機與模擬機".

**1. Rehearse on the emulator first** (no hardware; the same host code over a pty to the C firmware, the one the board runs, on the plant and six drive models; `--machine emu`, the default):

```
uv run python -m host.server 8731 --machine emu            # the server owns the emulated link; --scale < 1 runs it slower than the wall clock
uv run python -m host.client --hub emu:8731 verbs          # what this hub takes: each command's usage line (`<command> --help` says what it does; `verbs --full`: the wire rows, type/action/lease/args)
uv run python -m host.client --hub emu:8731 power enable   # then the hold / Balance verbs from `verbs`
uv run python -m host.client --hub emu:8731 status         # the machine as an agent needs it: power and the verbs back to `on`, mode, pose, driver, what is under way
```

What a command prints (`host/client/envelope.py`, `host/client/digest.py`): stderr the one-line banner, stdout one JSON document at the end, `{"ok", "verb", "result"?, "state"}` (`state`: the digest of the machine as the command left it) or `{"ok": false, "error": {"code", "message", …}}` (a move refused, or cut off before its end, names its id in `error.job`: `job <id>` says what became of it), and the exit code says how it ended (0 ok, 1 ran and failed, 2 refused, 3 timeout, 4 no connection, 64 usage, 70 internal (an error the client did not foresee, named in `message`), 130 interrupted (Ctrl-C: the lease is let go, the hub holds the machine where it is)). Without `--full` it is the short form (`host/client/brief.py`): keys that say nothing new are left out and numbers are rounded, nothing is renamed or moved, and `--full` on any command prints the whole document. `move`, `stream` and `park` return when the motion has ended (`result.outcome` `done`, else with `why`: a move's is its job record's, `short`, `stale`, `dropped` or `unknown`; a stream's is `short`; `move --no-wait` returns with the plan); `move --target home` goes to the hub's home pose (`hello.home`), and `run` of a routine with the plate elsewhere goes there first by itself. `move`, `stream` and `run` each return the same `result.score` (`host/base/tracking.py`, one owner, one name and unit per field): `secs`, `samples`, `track_mm`/`track_deg` (`max`, `rms` of the plate's distance from the setpoint the host was commanding; `track_mm.at_s`: when the worst was, s from the window's start), and, for a move or a stream, `final_mm`/`final_deg` from the target, `reach_s` (first within `tol`), `settle_s` (within it and stayed), `late_s` (a move's `settle_s` less its planned `T`; null when it never settled or there was no plan). A move or stream is scored on the hub's frames (~30 a second, so a time is good to ~0.03 s); a `run`'s score is the recording's own, computed once at its export from the 200 Hz samples over the script (`meta.tracking` of the run file, also in `runs list`: any recording of a session or a script carries it, so `rec start` … `rec end` around a move gives it at 200 Hz); a run with no recording has none. The measured pose is the encoders' FK, so a score also carries `read`: `age_ms` (`max`, `p95`, `at_s`: when the oldest was) of the oldest drive's newest read, `stale_share` (the share of samples past the firmware's `FW_READ_FRESH`, a read it calls "not where the leg is"), and, from a recording, `lag_deg` (how far the command moved while the read aged) and `follow_deg` (how far the read stood from the command when it was taken, in crank degrees): a sample with a read past that limit is left out of `track_mm`, `track_deg`, `final_*`, `reach_s` and `settle_s` (the plate was not measured there; `samples` counts the rest, and fewer than two says `measured: false`); a large `lag_deg` with a small `follow_deg` is a late read, both large is a drive that did not follow (`tools/score_tapes.py` lists each tape's largest errors with this cause; the run file keeps `extra.read_age`, ms per leg, and frames carry `host.readAge`). A score with too few samples says `measured: false` and why, never an estimate;  a timed trial returns its verdict, and a failure names the checks that did not pass. `state.mode` is the control mode that holds the plate and stays after a move or a run has ended (the plate is held where it stopped); `state.busy` is true while a move, a script, a stream or a balance trial is under way (`state.script` names it: `label` "Routine wave" for a saved routine). A `run` that did not play out (a Stop, a fault) fails with exit 1 and keeps its `score` and `recorded` in `result`. A fault's report carries `state.next`, the power verbs that take now in the order back to `on`. In the emulated world `state.ball` is the ball's `[x, y, z]` (world mm: x, y are the plate's mm while it is level), absent without a ball. The routes (`robot`, `deploy`, `runs frames|get|tape`, …) print the same envelope, their body under `result`. Every command claims the lease by itself and drops it when it ends: a `claim` alone leaves no holder.

Tests: `tests/test_real_emu.py` (cold boot, enable, hold, stop, resume; Balance hold; a lost uplink; a dead G474), `tests/test_emu_stall.py` (SIGSTOP: a short stop is no loss; past `EMU_HANG` the loss and the reconnect), `tests/test_clock_cap.py` (the link clock's cap), `tests/test_emu_hang.py` (the silent F5 hang injected: fault, release, Enable), `tests/test_wire.py`. The scripted-G474 supervision tests are being re-covered in the daemon (#1561).

**2. The calibration file** (the host refuses `real:` without it, naming what makes the missing part). `<state>/calibration.json` (or `SP2_CALIBRATION=<path>`; the state-dir rule is in `workflow.md`), written by hand once (the order above), then by the calibration verbs:

```
{"version": 1,
 "legmap": [1,2,3,4,5,6],      # §1: CAN address of leg i, from the wiring (`cal wiring` and its motion tier check it)
 "sign":   [1,-1,1,-1,1,-1],   # §1: +1 if +q turns leg i's motor forward
 "turns":  [0,0,0,0,0,0],      # §1.1: whole crank turns off (the camera)
 "zero":   [0,0,0,0,0,0],      # §2: encoder zero error, crank rad (the camera -> Host.cal)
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

The lease (`hwc.serve.lease`, `host/session/leasing.py`) says who commands: everyone watches; a `claim` (sent by each client on every `hello.leaseRenewS`) takes or renews it, Stop is every page's, a refused command is answered `Refused` with the holder. A script or agent is one more page of that server. `--log` also writes every byte both ways to `<log>.raw.<n>` (closed segments `.gz`; nothing is deleted by the log, the ops backup archives them) （讀回見 `host/base/eventlog.py` `read_raw`，解成事件見 `host/shadow/events.py`）. Every STATUS carries the firmware's source hash (`fw`): the log records it at connect and whenever it changes. The session opens only once every leg reads valid and the host has mapped the clock (`host/session/ready.py`: `READY_TIMEOUT` 15 link s, else the error names the legs or the clock); a machine it finds `on` is told `stop` (never resumed: `power enable` is the operator's). The port is opened exclusively (a second host process is refused).

**A Balance trial** takes any scale in (0, 1] of the certified tilt cap, 1 when the request names none (`host/served/realmodes.py`), and is judged by `host/safety/ladder.py`. A tilt too small to move the ball passes nothing (REAL 2026-12-12: 3° held it for 28 s), and the plate's motion is bounded by the crank's limits at any cap (`control/feasible.py`). A scripted routine is certified and refused (never slowed) past the crank's speed or acceleration limit, and its `amp` (0 < amp ≤ 1) is the operator's own dry-run multiplier. A recording's name is a file in `design/out/runs`: `index` and an existing name are refused.

**4. First powered steps (order matters, a hand on the supply, §0 rules apply)**: `status` (state `off`, six finite encoder reads, `link.bad` = 0, `link.missed` ~ 0) → `power enable` (holds where it lies) → hold → `power stop` (braked, holding) → `power enable` again. `release` has no pose guard: at any pose the machine reaches, 2.0's 16:1 gearbox holds the released plate by its friction or lets it sink a little (12-01; the 5° tilt guard was 1.0's, which had no gearbox). Only the state and the firmware's at-rest rule refuse it. Powering down is home → landing pose → release; the host has no landing-pose notion yet (the blocks' design is §1.1's open call), so z is not guarded. SIGTERM/SIGHUP/Ctrl-C on the server stop the drives (braked, holding) and let the port go.

**5. What the link does when it breaks (verify each on the real machine once, with the plate level and low)**: unplug the USB cable with the drives on → the host reports `fault: link lost` within 50 ms, the G474 (silent PC, 250 ms) faults and holds (STATUS stays 800 Hz in every state; a G474 that stops *applying* TARGETs, `STATUS.tgt` standing still, is read as lost too); replug → the host reconnects, the machine reads `fault`/`stopped`, nothing re-enables by itself; `power clear`/`enable` is the operator's. Kill the host process → same on the G474's side (`close` sends `stop` when it can). Frames are not written while the status is stale (the host then extrapolates the last reads; in the emulator that sagged a platform held at home by 5 mm / 1.2° before the rule, 30 µm after). **Not measured, to measure here:** real USB latency and jitter (the sim assumes `host/link/usb.py` LATENCY 0.125–1.125 ms, `TICK_JITTER` 30 µs, ASSUMED; `Session.report()["tick"]` gives the host's tick lateness p50/p99/max, `link.max_gap` the longest STATUS gap, `link.missed` lost STATUS frames), whether the OS keeps 800 Hz on this Mac under load (`overruns`).

## 2. Encoder zero error and the plate's level (the largest single loss)

| | |
|---|---|
| Measured | per crank the encoder zero error `z` (6 offsets, `Cal.zero`): the crank the camera sees minus the crank the encoder reads, at rest |
| How | the vision zero: `host/camera/visionzero.py` (two trusted stills whose camera cranks agree within `camnoise.AGREE_DEG`; all six legs' whole turns written from their mean, and the fractions too near home only (`keep_fraction` away from home) through `host/calrun/rezero.py` — the camera is the authority, no encoder agreement gates it) |
| Safety | nothing moves: the G474 relabels its frame (ORIGIN); the plate stands still |
| Sets | `Cal.zero` → `Host.cal` (the host trims by it at rest, `host/session/host.py _retrim`); the plate's own level is the IMU's (`imu.level_rad`, `host/cal/imucal.py`, adopted by `imurec level`: its one writer) |
| Accept | the two stills agree within `camnoise.AGREE_DEG` on every leg |

**What the sim shows.** A hidden encoder zero error `z` (6 crank offsets) makes the plate stand at `FK(IK(sp) + z)`: 0.5–1° of tilt at home and mm-level offsets across the workspace for z ~ N(0, 0.02 rad) (raw residual over 20 test poses: **max 3.1 mm / 1.10°, rms 1.27 mm / 0.43°**). The zero error is what limits Balance's standing error after a disturbance, so it is fixed before anything that moves.

**One owner per number.** The zero has one source, the camera (two stills in Vision apply, `host/camera/visionzero.py`; one trusted still in the zeros check, `host/calrun/zerocheck.py`); the plate's level has one, the IMU (`imu.level_rad`; `tests/test_write_path_guard.py` pins its writers). The ball-stop procedure (Balance holding a ball at rest at 7–14 bases, a homing solve on the tilts) was removed (#899): it never ran on the real machine (the real zero is the vision's), and a second human-placed-ball producer of the same numbers was a second source of truth. The IMU stills → zero and level path (retired in phase 3, #958; its code is at the tag `archive/calib-pre-rewrite`) was built and tested but wired to nothing: #501 (about 1.3° in z and 1° in tilt against the camera, unisolated) decides whether it becomes the no-board path into the same record.

**Procedure:**
1. Plate at rest at home, camera on, the legs not yet re-zeroed by it. `cal vision-apply`: still 1, still 2 (each `e_deg`: camera crank minus read crank, per leg); the two stills' camera cranks must agree within `camnoise.AGREE_DEG` (`host/camera/visionzero.py` `_stills`). The reads themselves gate nothing: `e_deg` is the recorded residual, not a vote.
2. The truth is the stills' mean camera crank; all six legs are re-zeroed to it — whole turns and fractions (`host/calrun/rezero.py` via `calwrites.zero_from_truth`), trusted by the same commit. No encoder agreement gates the write (#1664), and no verify still follows: the apply's own commit is the proof. Away from home only the whole turns are written (`keep_fraction`), the zeros stay doubted with the fraction pending near home, and the turns are proven from the check's still (`host/calrun/zerocheck.py`).

## 3. The drives' model: `hw/servo.json`, a bench fit

| | |
|---|---|
| What | one SERVO42D's response: td 0.816 ms, kp 450.4, kv 389.0, its torque ceilings, and the rotor inertia J0 128 g·cm². Every simulated drive, the host's plan and the stall trip read it (`hw/servo.py` `load`) |
| How found | one drive on the bench, 2026-10-17: `bench/results/2026-10-17-servo42d-id3` (free shaft, vFOC, 3000 mA, gains [1024, 10, 0, 0]) and `bench/results/2026-10-17-servo42d-load` (a printed arm with 0, 2 and 4 coins: J0 and the torque). The method is [servo42d-model §9](hardware/servo42d-model.md). The code is `mech/servo_fit.py` at commit `1baffbe5d` (`npm run servo` there; with `mech/servo_bench.py`, `bench/metrics.py`, `bench/load_report.py`, `bench/load_inertia.py`). Run again on 2026-12-25 it gave the same bytes: sha256 `353540593affd39f1c107ae5e3c4c3162d1961ac2bc1c27bf95e4d49405116ab` |
| **A new fit is needed** | when the drive changes: another motor or drive, another working current or other gains than those above, another drive firmware. Nothing notices it by itself: `hw/servo.py` refuses the file only when the motor's datasheet constants it was fitted with change. Record the new drive on the bench as above, run the fit at that commit, and commit the file with its new checksum here |
| Not known | **the six drives on the machine were never identified.** A fit of the `excite` recording (`git show 19be10701:ident/servo.py`, `ident/cascade.py`) gave hidden drives back in the in-process simulation (td within 0.1 ms, kp and kv within 1 %), but not from a hub's tape: on 2026-12-25, two tapes of the served emulator with the nominal drive, 30 simulations each, ended at max\|g\| 1.4e-3 and 3.8e-3 against the tolerance 1e-3, off by kp +1.2 and +4.3 %, kv −2.1 and −3.6 %, td −0.25 and −0.27 ms. It was deleted (2026-12-25) |
| J0 | known to 80–165 g·cm² (how the printed arm's mass is split: mechanics §2 E1). kv does not absorb an error in it: ±20 % leaves a crank residual of ~0.06° in the simulation (#1387) |

**The `excite` routine** (`host/routines/generators/excite.py`; the stream is `host/rules/excite.py`) stays as a motion: 7 s about home, one 10-line multisine, 2–79 Hz, scaled so that its peak crank acceleration (4,794 deg/s²) is inside the plan room's cap A_PLAN (4,943; `tests/test_excite_admission.py`). It is the most violent move the host makes at home, so on REAL compile it at `scale` 0.25, then 0.4, and check the log's peak motor speed ≤ 1500 RPM and no 0x9D/0x3E flag before scale 1; plate level (§2 first), a hand on the supply.

## 4. Camera: latency, noise, intrinsics

| | Latency | Noise | Intrinsics |
|---|---|---|---|
| Measured | exposure → host (s) | marker/ball pixel scatter at rest (px) | focal length, principal point, board orientation, the acrylic |
| How | `ident/latency.py`: plate moved by a 2.3/1.7/1.1 Hz multisine (6° roll, 5° pitch, 4° yaw, ~15 mm/s), markers seen; scan τ so the pixels at arrival match the encoder-driven prediction at arrival − τ (offset per marker removed), parabola through the minimum. 5 s | the pixels' scatter on a still plate, 50 frames | pixels vs the encoder-driven prediction at ≥ 10 poses: f, cx, cy. The model (`hw/camera.py`) is the rig's pinhole + two acrylic slabs |
| Safety | small amplitudes | none | none |
| Sets | `CameraSpec.latency` | `CameraSpec.noise_px`, `noise_d_px` | `rig.json camera` (`twin/camera.py SPEC`) |
| Accept | **τ ≤ 30 ms (H7): if the measured τ̂ is above it, stop and report.** sim: **|τ̂ − τ| ≤ 0.03 ms** for τ = 12, 31, 58 ms (frame = 8.3 ms); real: repeat gives ± 0.5 ms | rms within 10 % of the repeat | residual rms ≤ 0.3 px |

Latency sd from the fit is 0.04 ms (467 frames, 0.5 px rms); real USB jitter will dominate: use the spread of 3 repeats, not this sd. **[open]** The camera's image +x vs world +X (board orientation) and 102° diagonal vs horizontal: the intrinsics fit must decide the second (f and the aspect), the first is the user's mounting call and shows up as a 90° rotation of the marker response.

### 4.0 The real camera's frames and H7 (`vision/`, docs/hardware/camera.md "視覺管線")

The frames reach the host as `hw.camera.Frame` from `vision.sensor.VisionSensor` (`host/server.py --camera usb:0`; `video:<file>` replays a recording on the same path; `sim`, the default, is the unchanged simulated sensor). **Nothing here has touched hardware**; the detector's accuracy is against the model's own synthetic frames (pixel rms 0.06–0.18 px against the 0.6 px the filters assume; d_px −1 px biased until a bench measurement sets `edge_bias`).

**H7 by an LED, `uv run python -m ident.camlatency flash --camera usb:0 --serial <device> [--n 40]`** (`ident/latency.py`, the estimator from motion, checks the hub's own: `tests/test_tau_estimators.py`). An LED in the camera's view is switched at random times against the frame clock; the first frame lit by more than half is found; **τ̂ = median(frame arrival − switch) − Tf/2** (exposure middle → the frame at the host after decode and detection, what the filters get; Tf/2 is the mean wait of a uniformly phased exposure), and the same for the driver stamp (the stamp lag, `--stamp-lag`). Spread = the median's standard error over n flashes and the flasher's declared delay (`delay`, `delay_sd`: ~1 ms for a native-USB LED board; **a screen is no flasher**: 30–60 ms of unmeasured delay, and the headless OpenCV has no window). Verdict: τ̂ > 30 ms → **STOP** (exit 2; reported, nothing compensated, no latency is written anywhere), τ̂ + 2σ > 30 ms → MARGINAL (3), else PASS (0). Check without hardware (`--selftest`: a software camera and LED of known τ, wall-paced; the pipeline's own overhead, the source's sleep granularity and ~1 ms of detection, is part of what a real run measures too): true 12 ms → **15.3 ± 0.6 ms** PASS, true 36 ms → **37.5 ± 0.5 ms** STOP (exit 2); stamp lag 0.5 / −0.9 ms. On a machine at load 160 the per-flash scatter was 24 ms (stalled threads) and the median still lands near the truth but the spread is meaningless: **measure on a quiet host**. `tests/test_vision_latency.py` pins the estimator against drawn flashes (τ = 12–58 ms within ±1 ms, outlier frames, flasher delay, the STOP gate).

### 4.1 Camera extrinsics: where the ball camera is (needs ≪ 2 mm)

Balance's sensitivity sweep (`cam_mm`): a camera 2 mm off leaves 2 of 400 trials unsettled (p90 +0.33 s), 5 mm leaves 241 of 400, and the CAD places a camera only to a few mm and a few tenths of a degree. In the sim, resecting it from the plate's marker pattern at 24 poses (eye, turn, focal scale and principal point) left plate-plane rms **0.07 mm mean, ≤ 0.125 mm worst at ball height 80 mm** and turn error ≤ 0.06° (8 poses: up to 0.33 mm). An unfitted 5 px principal-point offset costs 0.45 mm. That fit is not in the tree; the board fit (`host/cal/boardfit.py`) solves the camera's eye and turn from the board.

### 4.2 Geometric identification: zeros, backlash, the lens and the board from encoder ↔ vision stills (12-01)

**Why, the error model, the models tried, the numbers: [`geometric-identification.md`](geometric-identification.md)** (the research's one record; raw data `bench/results/2026-12-01-geomid/`). In short: crank error = zero + backlash + residual + vision noise (0.03°); the zero and the backlash are one number per leg each; the residual grows with the distance from home, so the model is accepted by region. The legs stay at CAD: fitting their 66 deviations moved the joints 12–19 mm off CAD to absorb the backlash (fake precision, outside the motion space's certificate).

**Model** (sources decoupled from the core: a plate-pose source is a module with parameter blocks, `host/sense/`; vision now, plate IMUs and manual references later).

| Block | Where | Refit when |
|---|---|---|
| lens (9: fx fy cx cy k1 k2 p1 p2 k3) | `host/sense/lens.py` | the lens or camera is changed |
| camera (6: eye mm, turn deg) | `host/sense/board.py` | the camera is remounted (otherwise permanent: the world anchor, it also settles the board's 3-fold twin) |
| map (3 per corner, mm) | `host/sense/board.py` | a new print of the board |
| place (x, y mm, yaw deg) | `host/sense/board.py` | the board is put down again (a few stills) |
| target (squares, square, marker, surface, dictionary, plate) | `vision/target.py`; the board in use is the calibration plate's `PLATE_TARGET` (`vision/plate.py`, docs/hardware/camera.md) | config, not fitted |
| zero (1 per leg) | `mech.legs`' z | a drive is remounted or re-zeroed |
| backlash β (1 per leg) | `kin/lash.py`, `mech.lash` | a gearbox is rebuilt |
| legs' geometry (66: pivot, axis tilt, crank, rod, plate joint) | `kin/mech.py` | held at CAD (the block stays for a rebuilt mechanism) |
| imu: level (2), mount (3 each), bias (3 each) | retired in phase 3 (#958; code at the tag `archive/calib-pre-rewrite`) | the IMUs were fitted (no hardware yet: sim-tested) |

The fit (a robust sparse bundle adjustment) is gone with the rest of it. The identified IK reads encoder angles: `kin/mech.py` `identified` (the one builder) turns each crank's basis by its zero and wraps the legs in `kin/lash.py` `LashIK` (encoder = crank − β/2·tanh(load/2)). Identifiability in sim (the retired tests, tag archive/calib-pre-rewrite) and the REAL pilot's pixel error: [`geometric-identification.md`](geometric-identification.md) §1, §5.

**Record, fit, scorecard, accept**: retired. Geometry is frozen at rev 2009 and nothing fits it now; the fit, its scorecard and its anchor are in the archive tag `archive/calib-pre-rewrite`, and [geometric-identification](geometric-identification.md) keeps the method and its numbers. The sections already written to a store are read as before (below).

**Apply** (`host/rules/applied.py` `geom`). A hub applies the accepted identification when its session opens (`host/session/host.py` `use_ik`): the host's IK and FK are the zeroed legs, and **the backlash is part of the trim's target** (`_trim_target`: the calibrated zero error plus β/2·tanh(load/2) at the setpoint), ramped at `host/rules/level.py`'s rate within the trim's share of the acceleration cap. Driven through the IK instead, crossing the band at a fast move's pace would ask ~2500 of the 5000 deg/s² cap, and at speed the static load is not the drive's. So the compensation is exact at rest and lags in fast motion. The vision judge (Measure, the skip watch) gets the same legs, backlash included, with each still (`host/camera/visionwork.py` `applied_geom`). A fit accepted later takes effect at the hub's next start. SIM is the identified machine too, from the same store: the emulator and the SIM hub's host read REAL's accepted fit at each start (`host/emu/geomsim.py` `load`; no export step, #919; `--geometry cad` on the emulator is CAD). The plant lays the legs out from it (`plant/identified.py` `overlay`, `Plant(mech=)`: zeros in `z`) and its drives carry the backlash (`Plant(lash=)`): each encoder reads its crank less the offset at the plate's pose (`Plant.sync_backlash`), and the drive's servo tracks that encoder. Two approximations: the offset is taken once per batch of plant steps (the plate moves little within one), and the dead band's hysteresis is not modelled (a crank reversing its side moves at the servo's rate, not through the gap). A pose with no load to rest on (`LashIK.offset` raises) holds the last offset. A file fitted against another `rig.json` is refused (stamp `host/link/calgeom.py` `geom_of`). `cad` (the retired fit's `cad_dev`) stays 0 with the legs at CAD (a zero and a backlash move no joint).

### 4.3 Recovery after a calibration alarm

The camera establishes the encoder reference. The IMU tilt watch signals a disagreement at rest. The camera slip guard can hold the platform at its current pose during motion with the drives powered. One action recovers from any of them: `cal recalibrate`, the control page's **Calibrate** button (`host/served/recalibrate.py`). It photographs the plate where it stands, corrects the zeros, goes home slowly, photographs again and trusts what it sees there. At home it then plays one 16 s prepare motion (`host/cal/prepfit.py`): the stills measure the base's level and the gyro-against-encoders turns check the six legs; it stores the level when the fit passes, names a slipped leg's motor, and measures nothing (still done) where the store has no IMU section or the IMU is silent, unless the stored level is stale, when it ends `level` saying why. A level measured before a later zero is stale, and `readiness balance` refuses Balance for it. It ends holding at Home, or says in one line why it could not. Stop ends it where the machine stands; Release and Motor off end it too. [Alarm behavior](slip-pipeline.md)

On REAL, camera calibration and its explicit verification turn the lamp to full brightness and set exposure to 20 ms. When the still confirms only the whole turns, those settings stay active for the slow move to Home. The service restores the normal camera profile and prior brightness when the proof ends or the session changes. A manual brightness change takes precedence. The camera must still see enough consistent board or sticker corners to qualify a still or support the recovery move.

The job walks these stages; the single verbs do the same by hand:

| Calibration stage | Next step |
| --- | --- |
| Unconfirmed | Keep the platform still. If the board state is `on`, use `power stop` to hold in `stopped`. Run `cal vision-apply` at this pose (`status` names `cal recalibrate`, which does every row). |
| Whole turns confirmed | Enable and run `move --target home`. The planner reduces speed. The Rust controller holds if the camera evidence expires. After arrival, use `power stop` and run `cal vision-apply` again. |
| Home verified | Enable for normal motion. |

Off Home, the camera resolves whole turns only (`OFF_HOME_DEG`, [why](pitfalls.md#camera-off-home)). Near Home it also measures each leg's fractional offset. The console reports the current stage. If the camera loses evidence on the way to Home, recover from the new stopped pose.

Recovery Home uses a 0.30 s camera evidence lease and a 0.105 s capture-to-receipt allowance. The speed cap is `E_DEG / (0.30 + 0.105)` so the corresponding blind-travel budget remains 0.7914° per crank. The age allowance rounds up the optical flash mean 69.936 ms plus 2.33 times its 14.895 ms scatter; a still-unusable frame does not renew the lease, and an adverse observation or lost connection revokes it. These measurements do not establish a hard worst-case camera latency.

## 5. Ball: restitution and friction (not measured)

No bring-up step measures the ball. `hw/ball.py` carries literature values (golf: μ 0.18, e_x 0.1, Cross, Am. J. Phys. 70, 1093 (2002)); the Balance sim depends on them only through the bounce-on-release and the rolling. The fit that once produced them (the angled-drop map) is not built, and its consumers are gone. Until a measurement exists they stay wide priors in §7; the impact's tangential model is `plant/impact.py` (Routh–Coulomb + e_x, `docs/simulation.md`). **[open]** A ball-on-plate measurement is needed only if the ball's sim parameters prove to matter to the Balance margins (§7 sensitivity: the ball rows are not in the current sweep).

## 7. Randomization spec for RL: the uncertainty left after calibration

What RL may assume it does not know after §1–§4, per parameter: the **1σ left after calibration** is the range to randomize over (sample N(0, σ) truncated at 2σ; for a bias-like parameter the sim sets the identified value as the centre). "Measured" rows come from the runs above (sim, hidden truth); **[assumed]** rows are not measured by anything built: they keep a wide prior until the procedure named is done on the machine, then narrow to what it gives.

| Parameter (sim name) | Centre | 1σ after calibration | Source of the σ | Matters to |
|---|---|---|---|---|
| Encoder zero error z, 6 cranks (`CMachine.zero`) | `Cal.zero` | per crank **0.057° rms in the sim driver (max 0.14°) with the 14-hold plan; plan 0.14° rms** for the real machine (model with a 0.03° dead-band bias per base; 0.099° without; 7 holds 0.23°, 5 holds 0.36°); plate pose then ≤ 0.13 mm / 0.025° over the test poses (driver, max), `Cal.cov` is 2–3× conservative on that: sample from `Cal.cov` | §2 | `zero`, `z`, level: the largest single loss to Balance's standing error |
| Home tilt after calibration | 0 | ≤ 0.015° (measured, golf, 4 draws) | §2 | Balance |
| Dead band of the rolling friction (`level.FLOOR`) | 0.03° **[assumed]** | ±0.03° until a tilt ladder on the real plate | §2 | the level's floor |
| Camera latency (`CameraSpec.latency`) | fitted | sim **0.03 ms**; real ±0.5 ms (3 repeats) | §4 | `t_ms`, `lat` |
| Camera noise (`noise_px`, `noise_d_px`) | fitted | ±10 % | §4 | `cam_mm`, Balance's filter |
| Camera extrinsics, ball camera (`rig.json camera`) | fitted | plate-plane position **0.07 mm mean, ≤ 0.125 mm worst** (24 poses, principal point fitted, plate-pose noise 0.1 mm / 0.01° included; 0.03 mm with a perfectly known pose), turn **≤ 0.06°**; **0.2 mm / 0.1°** assumed on the real machine (lens-model error and the pose floor) until the residual and the subset check of §4.1 say otherwise | §4.1 | `cam_mm` (needs ≪ 2 mm), `cam_deg` |
| Camera intrinsics, principal point and f | fitted with the extrinsics | principal point ±2 px (fit), f 0.1 %; distortion not modelled | §4.1 | parallax of a ball at height |
| Drive delay td (`servo.td`) | the bench drive's (`hw/servo.json`) | **not measured on the machine**; legs ±0.1 ms about it (tick phase, physical) | §3 | tracking |
| kp, kv (`servo.kp`, `servo.kv`) | the bench drive's (`hw/servo.json`) | **not measured on the machine**; sample as one set with td | §3 | tracking, the hammer response |
| Rotor inertia J0 (`j0`) | the bench's (`fixed.j0` of `hw/servo.json`) | **80–165 g·cm²** (the arm's mass split, mechanics §2 E1; the twin's sensitivity to J0 ±20 %: §3) | §3 | `j0` (the inertia in the crank response: ±20 % → ~0.06° residual, not absorbed by kv), saturation |
| Torque ceilings (`hw/servo.py` tables) | the motor's at 24 V; no admitted stream reaches them (#1293) | not measured on the machine | §3 | saturation |
| Ball restitution e, friction μ, slip λ (`hw/ball.py`, `plant/impact.py`) | literature | **not measured**: wide prior; μ is unidentifiable in the strike regime of a bounce (contacts stick) | §5 | the release and the bounce |
| Plate mass / inertia **[assumed]** | CAD | ±10 % until weighed; weigh the moving plate + camera + cover once (kitchen scale, ±1 g → ±0.2 %) | a scale | J0-like torque scale, Jr |
| Back-drive friction per crank **[lower bound]** | 0.35 N·m (hw/params.py HOLD; the contact checks keep 0, the free fall) | ≥ 0.3463 N·m measured (12-05 e5-1205b: every released leg held, the largest gravity torque it carried); the upper limit is not measured. It holds: homing A is out (#373) | §1.1, §3 | safety, the landing |
| Belt compliance, gear efficiency **[assumed]** | CAD / 0.9 | wide: nothing measures them | none | bandwidth, torque |

**Check against the Balance tolerance list** (disturbance session, paired Monte Carlo, 400 trials; tolerated = nothing newly unsettled, median ≤ +0.05 s, p90 ≤ +0.10 s):

| Balance tolerates / needs | Edge | §7 / bring-up delivers | Margin |
|---|---|---|---|
| Camera position | 1 mm ok, 2 mm not; identify ≤ 0.5 mm | ≤ 0.125 mm sim worst; 0.2 mm assumed on the machine (§4.1) | 2.5× |
| Camera angle | 0.25° ok, 0.5° not; identify ≤ 0.12° | ≤ 0.06° sim; 0.1° assumed | 1.2× (**the thin one**: acrylic index lands here; the principal point is now fitted) |
| Exposure stamp offset (camera-to-host) | −10 ms ok, +10 ms not (+25 ms: 15/400 unsettled); know it to ≤ ±3 ms, err early | latency estimate (§4) ±0.03 ms sim, ±0.5 ms real (3 repeats) | 6× |
| Plate level / encoder zero | 2° ok, 3° not; aim ±1° | home tilt ≤ 0.015°, plate pose 0.07 mm / 0.009° rms (§2) | > 60× |
| kp, kv ×0.7–1.3; td 2–4 ms; J0 ×0.5–2; ball k ±15 %, mass ±20 % | all tolerated | the drives: one bench drive's fit, the machine's six not identified (§3), J0 80–165 g·cm²; ball rows above | not known for the drives |
| Camera noise | 0.2–1.0 px fine; 1–2 px: 959/1000; 2–4 px breaks the 5 mm settle test | `noise_px` measured to ±10 % (§4), but it is the camera's own: not a calibration lever | measure it first on the real camera; if > 1 px, the hardware or lighting, not bring-up, is what has to change |
| Latency 40–80 ms | fine | fitted | — |

**Rules for the RL range.** (1) Draw z from `Cal.cov` rather than a scalar: it is correlated (a few combinations of the six cranks are what the holds cannot see). (2) kp, kv and td are a *set* from one fit (§3): draw the set's scale factor, not each member independently. (3) Narrow a row only by a measurement in this file; a tolerance tighter than the row's σ overrides the 2σ range, and then the procedure above is what has to deliver it: the margin between the two is the number to look at.

## 8. Open items for the user

| # | Open | Why it is not decided here |
|---|---|---|
| 1 | CAN address ↔ leg and the sign of +q | Wiring; the wiring check's motion tier (§1) reports, the user corrects the file |
| 2 | Camera board orientation (4:3 long edge) and 102° diagonal vs horizontal | Mounting is the user's; the intrinsics fit (§4) decides the second |
| 3 | Marker pattern layout for pose rows (§2) | A printed pattern; 5 points over ≥ 60 mm with a non-symmetric arrangement works in the sim |
| 4 | The real rolling dead band (`level.FLOOR`, 0.03° assumed) | Needs the ball on the real plate: a tilt ladder of 0.05–0.2° |
| 5 | The camera's extrinsics (eye, axes, f) into `hw/camera.py` | Applied by the user once the real residual is seen (§4.1) |
| 6 | Real values for: back-drive, friction, belt compliance, plate mass | No hardware data; placeholders in `simulation.md` stay randomized (§7) |
| 7 | Task workspace size and centre (±25 mm, ±15°, ±20°) | Decides which camera poses are inside it: `CAM_POSES` (`BASES` use ±30 mm, yaw ±20°) are certified in today's motion space (`host/cal/calibrate.py`; regenerate them if the space changes) |
| 8 | The camera's lens distortion and the acrylic's index/thickness | §4.1 fits the principal point and f but assumes the rig's distortion-free pinhole + slabs; a mismatch lands in the eye and the turn (the angle margin of §7) |

## 9. Hardware requirements that fell out of phase 1 (for assembly)

| # | Requirement | Why / number | Source | Decision |
|---|---|---|---|---|
| H2 | **Extrinsics for the ball camera, once, rigid afterwards** (§4.1): the printed marker pattern on the plate (the same one §2 and homing option C use) | the ball camera must be known to ≪ 2 mm / 0.5° (Balance: 2 mm and 0.5° already leave trials unsettled; working aims 0.5 mm / 0.1°). The resection delivers ≤ 0.13 mm / 0.06° in the sim (24 poses, principal point fitted); the real floor is the plate pose from §2 and the lens model | §4.1, §7 | none beyond the pattern |
| H3 | **Camera mount stiff enough to keep the extrinsics.** Budget: aim 0.1 mm / 0.1° → keep a calibrated camera within **0.1 mm and 0.02°** (0.02° at a 300 mm lever is 0.1 mm) between calibration and use, including under the plate's peak accelerations and cable pull. Under-plate (ball) camera: bolted to the frame, no flex path to the cover, cover and lens locked (a wrong acrylic index looks like an eye shift and is absorbed in the angle, the thin margin of §7) | 0.5° / 2 mm is the failure edge, so the stability margin has to be several × inside it. Check on the machine: re-run §4.1 before and after a hard run; the fitted eye must move < 0.1 mm, the angle < 0.02° | Balance's tolerance list, §7 | the user: mount design |
| H4 | **Homing: no new hardware for A + C** (land on the blocks, confirm with the camera's marker pose); limit switches (D) or an absolute sensor per crank (E) only if C proves unusable on the real camera. The blocks are the only place the plate may rest: their repeatability sets A's margin (window ±11° of crank, expected ≪ 1°) | encoder is one motor turn, the crank 1/16 of it: a boot knows each crank mod 22.5°; a wrong turn moves the plate 11–17 mm | §1.1 | the user: block design, D/E |
| H5 | **The power-off back-drive test**, first thing on the hardware (§1.1 measure (i)–(ii)): home, drives disabled, read `0x35` on all six cranks; 10 repeats; does the plate fall to the blocks (spread ≪ 11°, expected < 1°)? if not, how far does it creep in an hour? Also gives the back-drive friction per crank. **Done in effect 12-05 (E5, e5-1205b): the plate does not fall, the friction is ≥ 0.3463 N·m (sim HOLD 0.35)**; a formal 10-repeat h5 run remains for the record | decides homing A vs B, the safety of a power cut, and a sim parameter | §1.1, §7 | the user: run it |
| H7 | **Camera exposure → host latency ≤ 30 ms** (ball stream; the board stream's is corrected for, not gated; the gate of §4 and `ident.camlatency`; Balance tolerates 40–80 ms in the sweep, so the gate is the safety margin, not a Balance requirement). A property of the bought camera and its pipeline (sensor mode, MJPEG vs raw, driver buffers, USB), not of calibration | bring-up *measures* it, it cannot lower it: `ident.camlatency` reports `tau`. **If τ̂ > 30 ms: stop and report it; do not tune around it** (no filter lead, no host-side compensation beyond the identified τ the models already use): the choice of camera or mode is the user's | §4 | the user: camera choice |
