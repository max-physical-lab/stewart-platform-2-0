"""The simulated machine (host/machine/machine.py's interface): the G474's own C firmware (host/emu/applib.py AppC) and
its six drives on the CAN buses (hwc/motor/emu/world.py) over the MuJoCo plant, in a process of its own time (no pty, no wall clock): the
machine a Runner (host/session/runner.py) steps.

Boundary (docs/entrypoints.md): this is the offline/batch/replay stack -- plant clock, deterministic per seed, never served.
The served machines (the SIM and dev hubs, agentbench, the served-path tests) are host/emu/emulator.py behind sp2-daemon (link
clock, prod-identical). A test that needs the daemon, the wire or the hub uses the emulator; one that needs seed-determinism,
hidden truth (`set_zero`/`level`) or many trials uses this machine. The stacks share the firmware, drives and plant below this
module; tests/test_sim_stack_parity.py pins where they must agree.

Booted (`booted`): the real firmware refuses drives found enabled at power-up (their crank angle unknown:
"enabled at power-up … qok 0"), so a booted machine is made the way the bench makes one, CONFIG then Enable, with the platform held
at pose 0 by a fixture while it boots (MuJoCo's gravity off: the unpowered plant starts at pose 0 and nothing falls) and let go once
the drives hold it (0.1 s of plant time; measured 11-30). Until the first `send` a stand-in host holds pose 0 (host/emu/board.py Ghost:
the firmware faults a PC silent for 250 ms).

What the host is told is the firmware's: `status` reads its core (sa_core_status), `power` is a POWER frame and a refusal is its REPLY's
words (ValueError). The drives are modeled from the SERVO42D fit (torque/speed/power limits, docs/hardware/servo42d-model.md): no
electrical working current is drawn, so current-dependent droop or dropout the bench shows at low current cannot be measured in SIM
(#1108, documented here so nobody reads a clean SIM run as evidence it cannot happen). The encoders' zero error is the magnets' (board.build's `err`, known to the host: `calib`); a zero error hidden
from the host (`set_zero`, `level`: q = crank − zero) is the magnets moved by it before the machine boots (the boot waits for the
first call that needs it, so a study sets it first). Picklable: the C state goes as bytes (applib.py AppC).
"""

from __future__ import annotations

import math
import os
from collections import deque
from collections.abc import Callable

import numpy as np

from hwc.motor import usb as usb_m
from hwc.motor.usb import Link
from hwc.motor import wire
from host.base.machines import RATIO
from host.link.calmodel import IDENTITY, Calib

from hwc.motor.linkvocab import HealthMsg, Status, StatusMsg
from hwc.motor import silence
from host.machine import motorsupply
from host.machine.machine import BootReference, check_enable

from hw.ball import BENCH
from hwc.motor.emu.drive import REPLY_LATE
from . import applib as A
from .corebuild import BUILD
from .plants import MujocoPlant
from hwc.motor.emu.record import record
from hwc.motor.emu import app, board as shared
from hwc.motor.emu.clocks import machine_clocks
from hwc.motor.emu.world import World
from hwc.motor.linkvocab import MPWR_ON

DRIVE_NAME = {v: k for k, v in A.DRIVE_C.items()}  # the firmware's fw_dv order -> the wire's names
BOOT_LIMIT = 5.0  # plant s the fixture holds for the firmware to reach `on` (0.1 s measured)


class _PlantClock:
    """The plant's time as the keeper's clock (host/safety/lastpose.py Clock)."""

    def __init__(self, plant) -> None:
        self._plant = plant

    def now(self) -> float:
        return self._plant.t


class CMachine:
    has_firmware = (
        True  # the C firmware writes its HEALTH frames (fw_app.c, 10 Hz); health() hands them over as the link does
    )
    hold_enable: str | None = (
        None  # the Enable hold (host/machine/machine.py check_enable): the whole-turn check's, or a caller's; None: nothing holds it
    )
    enable_check: Callable[[], None] | None = (
        None  # the whole-turn check: the Keeper (host/safety/lastpose.py) built on this machine sets it
    )
    boot_ref: Callable[[Calib], tuple[float, ...] | None] | None = (
        None  # the CONFIG reference the Keeper names (the simulated G474 sends no CONFIG: unused here)
    )
    gate: BootReference | None = (
        None  # that same Keeper, for the boot's seed (attach_gate; None: no gate, as before #343)
    )
    link = None  # (RtMachine.link: the USB link to a device; the in-process simulator has none)

    def __init__(
        self,
        ball: str | None = BENCH,
        seed: int = 0,
        booted: bool = True,
        jitter=REPLY_LATE,
        plant=None,
        tim=None,
        usb: bool = False,
        keep: int | None = None,
        addr=None,
        **plant_kw,
    ):
        """`plant`: a Plant the caller built (its magnets and clocks are its own; `ball`, `plant_kw` unused), not yet stepped
        if `booted`; else one drawn from `seed` (the magnets, the drives' clocks) with `ball` and Plant's `plant_kw`. `booted`:
        booted on (the fixture's boot) at the first call that needs the firmware; else a cold G474 until `configure`. `tim`: the
        G474's F5 timer (period s, phase s), default drawn with the drives' clocks (hwc/motor/emu/clocks.py machine_clocks). `usb`: a
        TARGET reaches the G474 over the PC's USB (hwc/motor/usb.py: its tick's jitter, the frame's latency; drawn from `seed`), else
        on the host's own step. `keep`: the newest entries each of its records keeps (hwc/motor/emu/record.py; None: every one)."""
        rng = np.random.default_rng(seed)
        (clocks, drawn), abs0, self.log = machine_clocks(rng, 6), rng.uniform(0, 2 * math.pi, 6), record(keep)
        tim = drawn if tim is None else tim
        if plant is None:
            mp = MujocoPlant(abs0, clocks, self.log, ball, powered=False, **plant_kw)
        else:
            if plant_kw:
                raise ValueError(f"CMachine: Plant arguments {sorted(plant_kw)} with a plant already built")
            if booted and plant.s:
                raise ValueError(
                    f"CMachine: the plant has run {plant.s} steps; a booted one starts at rest at pose 0 (or booted=False)"
                )
            mp = MujocoPlant.around(plant, self.log)
            abs0 = np.array([dv.abs0 for dv in plant.drives])
        self.plant, self.abs0 = mp.plant, abs0  # plant/plant.py Plant: what a Runner steps and reads
        self.err = shared.zero_error(abs0, RATIO)  # the encoders' zero error the host knows: q = crank + err
        self.zero = np.zeros(6)  # the one it does not (set_zero)
        self.calib = self.config_calib()
        self.t_app = (
            mp.t
        )  # the G474's boot: its motor supply is off from here, and the off-dwell counts from it (_supply_on)
        self.app = app.AppC(
            BUILD, mp.t, 0, fw_id=shared.FW_ID, tim=tim, fifo=shared.FIFO, lib=None, drives_switched=True
        )  # (dark: _supply_on)
        self.world = World(
            abs0,
            None,
            None,
            clocks,
            fw=self.app,
            addr=addr,
            believed=IDENTITY.legmap,
            plant=lambda _: mp,
            log=self.log,
            jitter=jitter,
            seed=seed,
            keep=keep,
        )
        self.board = shared.Board(self.world, self.app, self.calib, self.err, None, {"fifo": shared.FIFO, "lib": None})
        self.seq = 0
        self.down = None if not usb else usb_m.Pipe(usb_m.Draws(np.random.default_rng(rng.integers(2**63))))
        self.jitter = np.random.default_rng(rng.integers(2**63)) if usb else None  # the PC tick's σ (usb.TICK_JITTER)
        self.boot_on, self.configured = booted, False  # (`_up`: booted on at the first call that needs the firmware)
        self._health: deque = deque(
            maxlen=4096
        )  # (host s, HealthMsg) the C firmware wrote, handed over by _messages (health())

    def config_calib(self) -> Calib:
        """The CONFIG: the zero error the host knows and the homing turns in that same frame (q = crank + err - hidden zero: a hidden zero error moved the
        magnets, and the single-turn read follows it; the whole turns do not, as a calibration made at the mis-levelled pose has them, #442)."""
        abs0 = np.array([dv.abs0 for dv in self.plant.drives])
        self.plant.sync_backlash()  # the boot reads what the encoders read: the backlash at this pose (#308: `off` is 0 until the plant first runs)
        land = (
            self.plant.cranks()[0] - self.plant.q0 - self.plant.off
        )  # (the encoders' angles: the cranks less the backlash)
        return Calib(
            IDENTITY.legmap,
            IDENTITY.sign,
            tuple(
                int(k) for k in shared.homing_turns(abs0, land, RATIO, self.err - self.zero)
            ),  # (in the host's frame: its zero less the hidden one the magnets moved by)
            tuple(float(z - e) for z, e in zip(self.plant.encoder0, self.err, strict=True)),
        )

    def set_zero(self, zero) -> None:
        """A zero error hidden from the host (crank rad a leg: q = crank − zero), before the machine boots."""
        if self.configured:
            raise ValueError(
                "CMachine.set_zero: only before the machine boots (the magnets move with it; a booted G474 would see a jump)"
            )
        self.zero = np.asarray(zero, float)
        for dv, a, z in zip(self.plant.drives, self.abs0, self.zero, strict=True):
            dv.abs0 = (a - self.plant.ratio * z) % (2 * math.pi)
        self.calib = self.config_calib()

    def level(self, roll: float, pitch: float, extra=None, z: float = 0.0) -> None:
        """Pose 0 mis-levelled by (roll, pitch) deg and `z` mm, `extra` crank rad on top, as a hidden zero error."""
        from kin.crank import CrankIK  # lazy: defers numba

        p = self.plant
        zero = CrankIK(p.rig).solve([0, 0, z, roll, pitch, 0], p.q0) - p.q0
        self.set_zero(zero if extra is None else zero + np.asarray(extra, float))

    def boot(self) -> "CMachine":
        """Boot now (else the first call that needs the firmware does): a study that times from the booted machine starts here."""
        self._up()
        return self

    def attach_gate(self, keeper: BootReference) -> None:
        """The Enable gate of the real machine: the caller built the Keeper on this machine (`Keeper(machine, path)`, the class the hubs use,
        host/safety/lastpose.py: it sets `enable_check`, which `power("enable")` runs through check_enable) and hands it here, so the boot
        can seed its reference (`_boot`). The simulated machine does not import the safety package (import layers: emu is below safety)."""
        self.gate = keeper

    @property
    def clock(self) -> _PlantClock:
        """The keeper's clock: the plant's time."""
        return _PlantClock(self.plant)

    @property
    def rx(self) -> float:
        """The host time of the newest STATUS: the simulated reads are taken at the plant's now."""
        return self.plant.t

    @property
    def jumps(self) -> int:
        """The relabel count (hwc/motor/daemonmachine.py `jumps`): none here, the simulated G474's q is the plant's crank, continuous, and it relabels nothing."""
        return 0

    def calibrate_host(self, host) -> None:
        """The host's calibration of this machine: the magnets' zero error (a homed machine's; not the hidden one, set_zero)."""
        host.cal = np.array(self.calib.zero, float)
        host.trim = host.cal.copy()

    def configure(self) -> "CMachine":
        """A cold boot, as the hub boots the bench: CONFIG (the homing turns of the magnets where the legs stand now) -> `off`; the
        drives stay off. Until the first `send` a stand-in host speaks for the PC (board.Ghost: it holds the legs where they read)."""
        if self.configured:
            raise ValueError("CMachine.configure: the G474 is configured already")
        self.configured = True
        self._supply_on()  # (the bench's order: the host closes the motor supply, then CONFIGs; a no-op where _boot did already: #511)
        self.calib = self.config_calib()
        w = self.world
        self.app.rx(w.p.t, wire.encode(self.calib.config(self._seq()), self.app.mdef))
        w.emit()
        self.board.ghost = shared.Ghost(self.board, w.p.outputs() + self.err)
        shared.wait_state(self.board, "off", BOOT_LIMIT, self.board.ghost)
        self.app.up_bytes()  # (nobody was reading: the boot's frames are not a host's)
        if self.gate is not None and not os.path.exists(self.gate.path):
            # No reference on disk (a fresh trial): the previous session's stop is where the fixture holds the machine (pose 0, the encoders'
            # angles with the backlash offset: `truth`), not what the firmware picked at this boot (the CONFIG's turn against the single-turn
            # read: a flip there is what the Enable gate must hold, #343). A reference that exists is judged at the Enable, never overwritten.
            self.gate.seed(self.calib, None, self.truth().tolist())
        return self

    def _up(self) -> None:
        if self.boot_on and not self.configured:
            self._boot()

    def _supply_on(self) -> None:
        """The bench's start: the G474 boots with its motor supply off (the gate's pull-down), and the host switches it on once the off-dwell has passed
        (the firmware refuses an ON inside it: host/machine/motorsupply.py DWELL_S). The plant runs through the dwell first."""
        if self.app.motor_on():
            return
        while self.plant.t < self.t_app + motorsupply.DWELL_S:
            self._tick()  # (not step(): its _up would boot again, from inside the boot)
            self.plant.step()
        self._mpwr(MPWR_ON)

    def _boot(self) -> None:
        """CONFIG and Enable with the platform held at pose 0 (gravity off), then let go: the drives hold it."""
        self._supply_on()
        g = self.plant.m.opt.gravity.copy()
        self.plant.m.opt.gravity[:] = 0
        try:
            self.configure()
            t_on = self.plant.t
            self.app.prove(False)  # (a machine that is on already: board.py bring_up)
            self.power("enable")
            shared.wait_state(self.board, "on", BOOT_LIMIT, self.board.ghost)
            self.app.prove(True)
            # `on` comes before each drive's own arming ends (its ZERO, then its F5 stream): held until every leg streams (let go
            # sooner, the weight moved two legs still arming and their stream began 70 ms late, a step: measured 11-30)
            while {e[1] for e in self.log if e[0] >= t_on and e[2] == "f5"} != set(range(self.plant.n)):
                if self.plant.t > t_on + BOOT_LIMIT:
                    raise RuntimeError(f"CMachine: a drive never streamed within {BOOT_LIMIT} s of the enable")
                self.step()
        finally:
            self.plant.m.opt.gravity[:] = g
        self.app.up_bytes()

    def truth(self) -> np.ndarray:
        """The angles the encoders stand at now, in the host's frame (crank rad, 6): the plant's cranks less the backlash, the host's zero error
        on, the hidden one (set_zero) off. Not the firmware's reads: they carry its turn pick."""
        return self.world.p.outputs() + self.err - self.zero

    def _seq(self) -> int:
        self.seq = (self.seq + 1) & 0xFFFF
        return self.seq

    @property
    def t(self) -> float:
        return self.plant.t

    # ---- the host's side (host/machine/machine.py MachineView) ----
    def send(self, q, t: float | None = None) -> None:
        """Crank angles for host time t (the TARGET's tag): a USB frame into the firmware now (`usb`: when the pipe brings it)."""
        self._up()
        self.board.ghost = None  # a real host speaks: the stand-in stops
        frame = wire.encode(wire.Target(self.plant.t if t is None else t, np.asarray(q, float)), self.app.mdef)
        if self.down is None:
            self.app.rx(self.plant.t, frame)
            self.world.emit()
        else:
            assert self.jitter is not None
            self.down.put(self.plant.t + self.jitter.normal(0.0, usb_m.TICK_JITTER), frame)

    @property
    def qok(self) -> int:
        """The firmware's STATUS.qok now: bit i set = leg i's angle is valid."""
        self._up()
        return int(self.app.status(self.plant.t)["qok"])

    @property
    def lost(self) -> str | None:
        return None  # (the simulation declares no link loss: its status is always there)

    def power(self, action: str, leg: int | None = None) -> None:
        """A POWER frame (`leg`: the drive a leg action takes); its REPLY refused -> ValueError with the firmware's words. An enable runs the
        real machine's Enable gate first (check_enable: the whole-turn check, then the hold), so a held Enable never reaches the firmware."""
        self._up()
        if action == "enable":
            check_enable(self)
        self.app.up_bytes()  # (what was there is no answer to this)
        seq = self._seq()
        self.app.rx(self.plant.t, wire.encode(wire.PowerCmd(seq, action, leg), self.app.mdef))
        self.world.emit()
        for m in self._messages():
            if isinstance(m, wire.Reply) and m.seq == seq and not m.ok:
                raise ValueError(m.text)

    def motor_power(self, level: int) -> wire.MpwrState:
        """The motor supply's switch (MPWR) on the emulated G474, the same C core as the real one. The emulated supply follows the firmware's pin
        (hwc/motor/emu/world.py `_emit`, `motor`): an OFF the core takes unpowers the drives (silent, not enabled); an ON it accepts (the off-dwell passed)
        powers them up as the real ones do, and the firmware boots them again by itself. A refusal is a ValueError with the firmware's words."""
        self._up()
        return self._mpwr(level)

    def _mpwr(self, level: int) -> wire.MpwrState:
        seq = self._seq()
        self.app.up_bytes()  # (what was there is no answer to this)
        self.app.rx(self.plant.t, wire.encode(wire.MpwrCmd(seq, level), self.app.mdef))
        self.world.emit()  # (the supply follows the pin there)
        answer = [m for m in self._messages() if isinstance(m, (wire.Reply, wire.MpwrState)) and m.seq == seq]
        if not answer:
            raise ValueError("power motor: the emulated G474 did not answer")
        if isinstance(answer[-1], wire.Reply):
            raise ValueError(answer[-1].text)
        return answer[-1]

    def motor_supply(self) -> str | None:
        return motorsupply.supply(self.health())

    def current_health(self) -> tuple | None:
        """The emulated G474's last HEALTH while it is fresh, on the plant's clock (the clock its frames are stamped with: `_messages`); None: none, or
        a stale one."""
        return silence.current(self.health(), self.plant.t)

    def host_silence(self) -> silence.HostSilence | None:
        last = self.current_health()
        return silence.of([last] if last is not None else [])

    def config_ref(self, q_ref: dict[int, float]) -> None:
        """CONFIG with a whole-turn reference per leg (host/rtclient/machine.py config_ref, the same frame): the firmware's own fw_config_ref. A
        refusal is its reply's words (ValueError)."""
        self._up()
        if not q_ref or any(not 0 <= i < self.plant.n for i in q_ref):
            raise ValueError(f"config q_ref: want legs (0-{self.plant.n - 1}) -> crank rad, got {q_ref!r}")
        self.app.up_bytes()
        seq = self._seq()
        ref = tuple(q_ref.get(i) for i in range(len(self.calib.legmap)))
        self.app.rx(self.plant.t, wire.encode(self.calib.config(seq, ref), self.app.mdef))
        self.world.emit()
        for m in self._messages():
            if isinstance(m, wire.Reply) and m.seq == seq and not m.ok:
                raise ValueError(m.text)

    def fields(self) -> tuple:
        self._up()
        st = self.app.status(self.plant.t)
        return (
            wire.STATES[st["state"]],
            tuple(DRIVE_NAME[d] for d in st["drives"]),
            (st["fault"] or None) if st["has_fault"] else None,
            st["clearable"],
        )

    def status(self) -> Status:
        self._up()
        st = self.app.status(self.plant.t)
        return Status(
            st["t"],
            st["q"],
            wire.STATES[st["state"]],
            tuple(DRIVE_NAME[d] for d in st["drives"]),
            (st["fault"] or None) if st["has_fault"] else None,
            st["clearable"],
            st["now"],
            st["off"],
            st["back"],
        )

    @property
    def msg(self) -> StatusMsg:
        """The latest STATUS as the link keeps it (hwc/motor/linkvocab.py StatusMsg): the firmware's hash, the CONFIG crc it holds, qok."""
        self._up()
        return StatusMsg(0, self.status(), fw=shared.FW_ID, cfg=self.app.cfg_crc, tgt=0, ack=self.app.ack, qok=self.qok)

    def health(self) -> list:
        """[(host s, HealthMsg)] the firmware's HEALTH frames, oldest first. They are handed over when read: the firmware's TX buffer is
        bounded (64 KiB, sim_app.c SA_UP), so a caller reading over a long window reads at least every few tenths of a second."""
        self._messages()
        return list(self._health)

    def _messages(self) -> list:
        """The firmware's written messages since the last read; the HEALTH frames are kept for health()."""
        out = self.app.messages()
        for m in out:
            if isinstance(m, HealthMsg):
                self._health.append((self.plant.t, m))
        return out

    def take_load(self) -> np.ndarray:
        return self.plant.take_load()

    # ---- the Runner's side ----
    def pre_step(self) -> None:
        """A plant step's work before it (hwc/motor/emu/world.py World STEP without the plant step: the buses due, the firmware)."""
        self._up()
        self._tick()

    def _tick(self) -> None:
        w = self.world
        t = w.now = self.plant.t
        if self.board.ghost is not None:
            self.board.ghost.feed(t)
        if self.down is not None and t >= self.down.next:
            for frame in self.down.take(t):
                self.app.rx(t, frame)
        w.run_buses(t)
        self.app.run(t)
        w.emit()

    def post_step(self) -> None:
        pass  # (the reads come back over the buses, in pre_step)

    def step(self) -> None:
        self.pre_step()
        self.plant.step()

    def idle_until(self) -> float:
        """Nothing before then: the firmware's wake, a bus frame due, a USB frame in, the stand-in's next frame."""
        self._up()
        due = [
            self.app.next_wake,
            *(b.next for b in self.world.buses),
            math.inf if self.down is None else self.down.next,
        ]
        if self.board.ghost is not None:
            due.append(self.board.ghost.next_due())
        return min(due)


def machine_around(
    plant,
    tim,
    seed: int,
    booted: bool = True,
    level: tuple | None = None,
    keep: int | None = None,
    gate: Callable[[CMachine], BootReference] | None = None,
) -> CMachine:
    """The C machine around `plant` (not stepped; its boot is the first call that needs the firmware, unless the caller boots it), its
    F5 timer `tim`, and `seed` for what the machine draws (its bus clocks). `level`: (roll, pitch) deg of pose 0's hidden mis-level
    (CMachine.level), set before the boot: the CONFIG holds the turns the mis-level implies. `keep`: CMachine's. `gate`: builds the
    Enable gate on the machine (host/safety/lastpose.py Keeper; emu does not import it), attached before the boot's own Enable."""
    m = CMachine(plant=plant, seed=seed, booted=booted, tim=tim, keep=keep)
    if gate is not None:
        m.attach_gate(gate(m))
    if level is not None:
        m.level(*level)
    return m


def wired(
    plant,
    tim,
    rng: np.random.Generator,
    booted: bool = True,
    level: tuple | None = None,
    keep: int | None = None,
    gate: Callable[[CMachine], BootReference] | None = None,
) -> tuple[CMachine, Link]:
    """The live machine around `plant` (its drives on clocks from hwc.motor.emu.clocks.machine_clocks; not yet stepped if `booted`): the C firmware on its
    F5 timer `tim` and its USB link to the PC (hwc/motor/usb.py: the PC's tick, both pipes), drawn from `rng`. `booted`: booted on at pose
    0 (the fixture's boot); else a cold G474 configured where the legs lie (`off`, the drives off). `level`, `gate`: see machine_around. The host's
    calibration of it: `calibrate_host` (the magnets' zero error). The one wiring of the balance lag's fit (host/session/simtrial.py fit_lag)."""
    m = machine_around(plant, tim, int(rng.integers(2**31)), booted, level, keep, gate)
    m.boot() if booted else m.configure()
    return m, Link(np.random.default_rng(rng.integers(2**63)), (tim[0], plant.t + tim[1]), m.status())
