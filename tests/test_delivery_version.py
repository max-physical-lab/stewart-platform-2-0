"""VERSION (host/machine/timing.py) is the delivery measurement's code version: its terms hold the model's constants and the firmware,
not the Python that measures, so an edit to that code is unseen by the judge. This pins VERSION with a fingerprint of that code: every
repo module host/session/delivery.py imports, transitively (source/closure.py), comments, docstrings and annotations out. An edit
there fails this until one of:
  - the measurement changes (a timing, a drive or plant model, what delivery.py does): bump VERSION, remeasure
    (`npm run delivery`), then pin the new pair here;
  - it does not (a refactor, a module the measurement imports but never runs): pin the new fingerprint with VERSION unchanged, and say
    why in the commit."""

SELECTED_BY = (
    "control/*.py",
    "core/*.py",
    "host/*.py",
    "hw/*.py",
    "kin/*.py",
    "plant/*.py",
    "source/*.py",
    "space/*.py",
    "twin/*.py",
)  # host/session/delivery.py's import closure (127 files on 12-03)

from host.machine.timing import DELIVERY, VERSION
from source.closure import code_fingerprint, imports

# (VERSION, the closure's code fingerprint) when VERSION was last decided. 12-03: VERSION replaces the per-file code term; 12-04: the
# ESP link's wire messages and emulator bindings (host/link/wire.py, host/emu/applib.py), which the measurement never runs: VERSION kept; 12-04: kin/crank.py forward goes analytic (#326: the same pose within its tol, no chord history), the delivery table regenerated on felix with it (c1692b42): VERSION kept; 12-05: the link write and stall watch (#342, #344), and plant/plant.py _sync_backlash -> sync_backlash (#348), a rename: VERSION kept; 12-05: a Stop's brake and trim freeze (#347, host/rules/level.py), the watchdog reading the live session (#351, host/session/host.py) and space/clearstamp.py owning the clearance VERSION (#352): none runs in the delivery measurement, VERSION kept; 12-05: space/tracked_platform.py Platform keeps its rig (#337, an attribute no computation reads) and ruff-format reflows: VERSION kept; 12-05: a released drive's gearbox hold (#297, hw/params.py HOLD: frictionloss on disabled drives' cranks only, 0 on powered ones, so the powered delivery runs the same physics) and plant/stepper.py split: the Stepper class to plant/stepbind.py, the kernel stays: VERSION kept; 12-06: core/paths.py routines_dir and core/durable.py free_name and move_all (the routines store), the acceleration guard and the host keep their last step and command source for the cmd_step log (#384, host/safety/accel.py, host/session/host.py), none read by the measurement: VERSION kept. 12-06: one Enable gate for both machines (host/machine/machine.py check_enable, host/emu/cmachine.py attach_gate, 261ba868): the delivery run builds no Keeper, so the gate is a no-op there: VERSION kept. 12-06: the plant's model compiled once in its own process and loaded from a MuJoCo binary (plant/model.py, plant/mjb.py; plant/plant.py, plant/visual.py load it): the same model bit for bit (tests/test_mjb.py), VERSION kept; then the cache's write checks and rebuilds (the same model): VERSION kept.
# 12-06: plant/ loads the model from a MuJoCo binary compiled in a child (plant/mjb.py): the same model bit for bit (tests/test_mjb.py), VERSION kept
# 12-06: the concurrency hardening (control/estimator.py public accessors fq/noise_var/recent_frames, host/session/host.py last_fk/last_seen, ruff-format reflows) and source/arrays.py mapping Drift trees and collision meshes read-only (the same arrays): none changes what the measurement computes, VERSION kept
# 12-07: the host's source switch (host/session/switch.py, #384/#361; its bound derived from the held tracking error, each switch logged) and
# host/base/rigdata.py WAY_SPEED: a delivery run (seed 0, phase 0) calls the switch 3601 times and takes out no offset, so it sends the same
# angles; the way home is not planned there: VERSION kept
# 12-07: the power-off wait (an emulator --unpowered flag off by default, an Unanswered reboot, accessors, core/owner.py's lsof): a delivery run
# has the drives powered and its link up, so none of it runs: VERSION kept
# 12-07: host/emu/board.py homing_turns takes the frame's zero error (#442): a CMachine without a hidden zero passes the same err the magnets give,
# so the CONFIG, the boot and the measurement are the same: VERSION kept
# 12-07: the cooling fan moves to the G474 (#457): host/link/wire.py, host/link/wiremsg.py, host/link/wirefan.py FAN, FANST and HEALTH's fan tail, linkcore/linksup letting a FANST answer a command,
# host/emu/applib.py's bindings; a delivery run sends no FAN and its link answers none, and the core's fan_sync is a no-op at duty 0: VERSION kept, the delivery table
# regenerated with the new firmware term. (origin/main b88a20a81 already fails this pin at 3346a933fff7defe, before this change: another change's, not pinned here.)
# 12-07: ops split, phases 1-3 (hwc.ops delegates: core/{durable,proc,owner,paths}.py, host/jsonlog.py; the ops.json table in core/paths.py; source/provenance.py's parse of `git describe` is hwc's (#465); twin/tessellation.py stamp_problem and space/scene.py's refusal text (#467)): no computation changed: VERSION kept. Also, by their own commits' words, no delivery run reads: plant/loads.py without the base-acceleration machinery no host verb drives (5837d2701), the plants' cycles collected (3d7c19e60), host/safety/accel.py and the evals' accessors (c9cf459e5, a8c20289d), twin/tessellation.py (#410): not re-measured here.
# 12-07: the runtime's mesh queries are compiled instead of coal's (space/nbmesh.py, nbobb.py, collide.py), same verdicts on 100 000 seeded poses; a delivery run asks no collider: VERSION kept
# 12-12 (#582): the motor supply's switch and the dark start (#511/#512: host/emu/board.py, cmachine, host/link/linkcore.py, linksup.py), every CONFIG
# carrying q_ref (#517), the downlink counters (#519), the emulator's launch keyframe (94ddc7e44), a frozen trim following the zero (#563), and linkcore's
# non-STATUS receivers moved to host/link/linkrx.py (#578): a delivery run has the drives powered and its link answering, so none of it changes
# what it sends. Measured to prove it: `npm run delivery` on the code of this pin gives the same spread, peak, kvkp, even and every run, bit for bit,
# as the table of 12:00 the same day. VERSION kept
# 12-12 (#522, #575, #576): the emulator's drives with no supply take no F3/F5/F7/zero (host/emu/drivelink.py), a power-up ends UP_GAP after the drive says
# enabled (host/emu/world.py: it was an independent draw), CMachine.configure closes the supply first, a routine starts with an ease-in
# (host/served/realscripts.py). A delivery run's `.boot()` waits for the drives' power-up end, so the gap's draw moves its start by a few tens of ms: the
# same run measured on this code gives spread 2.494e-3 s, peak 327.9 (the table of 12:00: 2.478e-3, 326.5), the same model sampled from another instant,
# not another model: VERSION kept, the table of 12:00 kept (it is judged fresh by its terms; the publish step says so)
# 12-12 (#594): the emulator's `--powered` is the switch closed at boot (host/emu/board.py, World.settle_supply): the drives end as the old powered start left
# them (fed, answering, disabled), the firmware is switched in every build. The delivery measurement's start is the same: VERSION kept
# 12-12: the IMU identification (host/cal/imuid.py, imucal.section_of_identity, calreads.status's `imu`) joins the closure by import only: a delivery run reads no IMU
# calibration and sends nothing different. VERSION kept
# 12-12 (#522): a frame no powered drive acknowledges is retransmitted and cancelled by the port (host/emu/world.py). In one run the 12 such episodes are
# all at 3.0-3.8 s (the supply switch in the boot), the measured window at 8.3-10.8 s: the boot's timing moves, the steady state does not. Measured with and
# without it (the old code repeats bit for bit): spread 2.524e-3 s, peak 330.6 (without: 2.494e-3, 327.9), the same model sampled from another instant: VERSION kept
# 12-12 (#615, #616): renames of private names to public ones and attributes read directly (World._emit -> emit, host._trim_* -> trim_*, CMachine.link, claim_info on a hub with no session): no delivery rule or timing changed. VERSION kept
# 12-12 (#626, #628, #629): the `lost` text names the legs with no read (host/session/host.py), the power rules gain `next_steps`, a restore adjusts the zeros marker: no delivery rule or timing changed. VERSION kept
# 12-12 (hub startup): TORQUE_SHARE moved to host/base/rigdata.py, imudyn imports scipy.signal lazily: no delivery rule or timing changed. VERSION kept
# 12-13: the crank rest is read from cad/hardware.json (host/base/rigdata.py REST_DEG, still 16), the rig kinds have one owner there, the ball world records why the
# ball left (plant/ballworld.py `gone`), a deploy re-fits the ball lag (source/assetsfresh.py): a delivery run places no ball and sends nothing different. VERSION kept
# 12-13: the ball gets a breakaway angle (plant/rolling.py, hw/ball.py, #644); with it main's emu turn fault (host/emu/drivelink.py, #680) and a fault
# message (host/machine/machine.py): a delivery run places no ball, injects no fault and sends nothing different. VERSION kept
# 12-13 (#737): a measurement is kept per signature and copied instead of repeated: what measure() computes is untouched. VERSION kept
# 12-13 (#703): the compiled-model cache is bounded by size (plant/mjb.py gc): which model is compiled and measured is untouched. VERSION kept
PIN = (1, "87200f3ec1d84761")


def test_the_delivery_measurement_is_versioned_with_the_code_it_runs():
    files = sorted(imports([DELIVERY]))
    got = (VERSION, code_fingerprint(files))
    assert got == PIN, (
        f"the delivery measurement's code changed (closure of {DELIVERY}, {len(files)} files): {PIN} -> {got}. If what it measures "
        "changes, bump VERSION (host/machine/timing.py) and run `npm run delivery`; either way, pin (VERSION, fingerprint) in "
        "tests/test_delivery_version.py PIN"
    )


def test_the_closure_holds_the_measuring_machine():
    """The fingerprint covers the measuring machine, the servo and drive models and the emulator board (derived from the imports)."""
    assert {"host/emu/cmachine.py", "hw/drive.py", "hw/servo.py", "host/emu/board.py"} <= imports([DELIVERY])
