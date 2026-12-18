"""What a hello and a frame say of the machine itself, for any session that has a Host: the served one's
(host/served/realframe.py) build their `host` block and the machine-wide part of hello from here, once.

- `block(h, st, held)`: the frame's `host` keys the real host can report: power, pose, setpoint, crank targets, encoder angles
  and rates, `unreachable`, `lost`, `folded` (host/session/host.py);
- `machine_hello(...)`: hello's keys about the machine (rpmMax, torqueShare, ratio, f5Hz, clearWait, home, space, crank, balance,
  moveLimits from `move_limits()`);
- `Drawn`/`drawn(plant)`: the target's joint vector (the pages run no IK: they draw a pose from joints), per plant;
- `HelloView`/`hello_of` and `envelope`: the one hello and the one frame envelope both sessions build (host/served/realframe.py, space/report.py)."""

from __future__ import annotations

import hashlib
import json
import weakref
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from hwc import wire

from plant import joints
from hw.drop import judge_table

from host.base.rigdata import PLATFORM
from host.base.fwcfg import const
from host.cal import calib
from host.machine.absent import AbsentMachine
from host.machine.silence import HEALTH_STALE_S, HostSilence
from host.contract import verbs
from host.safety import boardstate, powerrules, powerview
from host.session.leasing import LEASE_RENEW_S
from hw.servo import RPM_MAX
from host.base.aim import Aim
from host.base.rigdata import MOVE_PEAK_MAX, REST_DEG, TH_MAX, TH_MIN, TORQUE_SHARE

CLEAR_WAIT, F5_TICK = (
    const("CLEAR_WAIT"),
    const("TICK"),
)  # the firmware's (fw_cfg.h): a cleared drive's wait, the F5 timer


# REST_DEG (host/base/rigdata.py: the crank angle of pose 0, cad/hardware.json): the pages' θ = restDeg − own-sense q (0° horizontal out, 90° up)


class Drawn(Aim):
    """What the pages draw without IK, per plant: its joint vector's qpos addresses and the target's joints (Aim). Not session state: a
    restored session walks from pose 0 again (the same branches: the cranks' kept by name)."""

    def __init__(self, plant):
        super().__init__(plant.rig)
        self.adr = joints.addresses(plant.m, plant.rig)


# plant -> Drawn, not the session's state (never written to a snapshot). Each plant's frames are built
# on one thread (its session's, simulate.py's, a restore's before it starts); entries are GIL-atomic
_drawn: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def drawn(plant) -> Drawn:
    """The plant's Drawn (built on its first frame: ~1 ms, the first in a process ~0.5 s)."""
    if (d := _drawn.get(plant)) is None:
        d = _drawn[plant] = Drawn(plant)
    return d


def known(a) -> list | None:
    """Crank angles or rates for a page; None while any is unknown (a machine still booting: JSON has no NaN)."""
    return a.tolist() if np.isfinite(a).all() else None


# the simulation has no host link, so no host silence: quiet false, why none
NO_SILENCE = HostSilence(False, 0, 0.0, None)
NOT_MEASURED = (
    f"not measured: no HEALTH from the G474 within the last {HEALTH_STALE_S:g} s (none has come, or the last is stale; sp2-daemon health "
    "events): the host's silence is unknown"
)


def silence_fields(silence: HostSilence | None) -> dict:
    """The frame's silence keys: `quiet` and `why` as the machine's silence says. None: not measured (no fresh HEALTH), so `quiet` is null and
    `why` says so; a machine with no fresh HEALTH is never read as not silent (rule 13)."""
    if silence is None:
        return {"quiet": None, "why": NOT_MEASURED}
    return {"quiet": bool(silence.quiet), "why": silence.why}


def block(
    h,
    st,
    held: str | None = None,
    doubted: tuple[int, ...] = (),
    motor: str | None = None,
    *,
    silence: HostSilence | None,
) -> dict:
    """The frame's host keys of the machine as its host knows it (`st`: the machine's status now; `held`: why Enable is held, the
    machine's hold_enable, its words for the page: which legs and how far: host/safety/lastpose.py; `doubted`: the legs that hold names in
    doubt, as data, so the page need not read them from its words (#392); `motor`: the motor supply switch, 'on'/'off', None: none to tell;
    `silence`: the machine's host silence (host/machine/silence.py): NO_SILENCE for the simulation; None: not measured yet (silence_fields);
    `quiet` and `why` while a silence is live)."""
    enc = h.enc
    return {
        "power": {
            "state": st.state,
            "drives": list(st.drives),
            "fault": st.fault,
            "clearable": st.clearable,
            "held": held,
            "doubted": [int(i) for i in doubted],
            "motor": motor,
            **silence_fields(silence),
        },
        "pose": h.measured().tolist(),
        "setpoint": h.setpoint.tolist(),
        "qTarget": known(h.q),
        "readAge": h.read_age_ms(),
        "q": None if enc is None else known(enc.q),
        "qd": None if enc is None else known(enc.qd),
        "unreachable": h.unreachable,
        "lost": h.lost,
        "lostCamera": h.lost_camera,
        "folded": h.folded,
        "cancelled": h.cancelled,
        # what the host did to the frame it sends in (#627: a stuck SIM was not judgeable after the fact, these counters were nowhere): the trim
        # now (crank rad, sent = q - trim; null: the machine's own frame), the ticks whose trimmed angles closed on no pose (the trim was
        # dropped and the host re-aimed at the raw reads' pose), and the holds it re-aimed after a loss
        "trim": None if h.trim is None else known(h.trim),
        "trimDropped": h.trim_dropped,
        "resynced": h.resynced,
    }


# what only a running mode has (the frame: a move's progress, a script, Balance's estimate, the stream's limit and
# walk and its filter (host/session/streammode.py Stream.state: target, moving, omega), a way out being certified, whose target it is):
# a frame says none of what its mode has not
MODE_KEYS = frozenset(("move", "targetBy", "script", "est", "limit", "walking", "certifying", "stream"))


def mode_keys(**v) -> dict:
    """The frame's mode keys, exactly MODE_KEYS (the simulated frame says what its mode has, the real one `no_mode()`: one list)."""
    if v.keys() != MODE_KEYS:
        raise KeyError(f"the frame's mode keys are {sorted(MODE_KEYS)}, not {sorted(v)}")
    return v


def no_mode(**running) -> dict:
    """The mode keys of a frame whose mode has none of them, but for `running` (the real machine's `script`)."""
    return mode_keys(
        **{
            **dict(
                move=None, targetBy=None, script=None, est=None, limit=None, walking=False, certifying=None, stream=None
            ),
            **running,
        }
    )


def move_limits() -> dict:
    """hello.moveLimits: the crank rig's move budget (deg/s) and theta range (deg); the legs bench checks its inputs against them."""
    return {"peakMaxDegS": MOVE_PEAK_MAX, "thetaDeg": [TH_MIN, TH_MAX]}


def machine_hello(ratio, home, safety, balance: dict, rig: str) -> dict:
    """hello's keys about the machine: the drive's ratio, the rest pose, the motion space's extents and crank bands, Balance's target.
    moveLimits only on the crank-level rig (the platform has no crank move: the page's `?? null` refuses it there)."""
    return {
        "rpmMax": RPM_MAX,
        "torqueShare": TORQUE_SHARE,
        "ratio": ratio,
        "f5Hz": round(1 / F5_TICK),
        "clearWait": CLEAR_WAIT,  # the page's words: the F5 timer; 0x3D to enabled again
        "home": home,
        "space": safety.extent,
        "crank": safety.crank,
        "restDeg": REST_DEG,
        "balance": balance,
        "judge": judge_table(),
        **({"moveLimits": move_limits()} if rig == verbs.CRANK else {}),
    }


def calibration_info(kind: str, path=None) -> dict | None:
    """hello.machineInfo.calibration: the file, its sha256 and its rev."""
    p = Path(path) if path is not None else calib.default_path()
    out = {"path": str(p), "sha256": None, "rev": None}
    if kind == "real" and p.is_file():
        data = p.read_bytes()
        try:
            rev = json.loads(data).get("rev")
        except (ValueError, AttributeError):
            rev = None
        out.update(sha256=hashlib.sha256(data).hexdigest(), rev=rev)
    return out


def identity(kind: str, rig: str, spec: str, build: str | None, device: str | None = None, calib_path=None) -> dict:
    """hello's keys that say which machine this is and what it takes, the same on every kind."""
    return {
        "kind": kind,
        "machine": spec,
        "machineInfo": {
            "spec": spec,
            "kind": kind,
            "rig": rig,
            "device": device,
            "build": build,
            "calibration": calibration_info(kind, calib_path),
        },
        "verbs": verbs.hello_verbs(kind, rig),
        "leaseRenewS": LEASE_RENEW_S,
        "powerWords": dict(powerrules.WORDS),
        "boardStates": {"layers": list(boardstate.LAYERS), "states": boardstate.STATES},
    }


def can(host, machine, kind: str, rig: str = PLATFORM, failed=None) -> dict:
    """frame.power_can now (the caller holds the tick's lock on the real machine: Host.reads under it)."""
    return power_can(powerrules.can_all(powerview.view(host, machine, failed=failed), powerrules.Ctx(kind, rig)))


def recal_legs(calib, keeper) -> tuple[int, ...] | None:
    """The legs a re-zero would name (those the keeper doubts; empty: all), None with no calibration file behind the session, where
    host/calrun/calwrites.py refuses every re-zero."""
    if calib.rev is None:
        return None
    return () if keeper is None else tuple(keeper.doubted)


def next_steps(host, machine, kind: str, rig: str = PLATFORM, failed=None, lock=None, recal=None) -> list[str]:
    """frame.host.power.next now: the power verbs that take, in the order back to `on` (host/safety/powerrules.py next_steps), for an agent: the one
    builder of the frame's and of Session.report's (`lock`: the caller does not hold the tick's, the view takes it for its reads). No device:
    none, every verb is refused until the hub has opened it, which it does by itself (host/served/relink.py)."""
    if isinstance(machine, AbsentMachine):
        return []
    return powerrules.next_steps(
        powerview.view(host, machine, failed=failed, lock=lock, recal=recal), powerrules.Ctx(kind, rig)
    )


def power_can(can: dict) -> dict:
    """frame.power_can: null = may; a code = may not (hello.powerWords[code]); reboot, when it may: {legs}."""
    return {a: (({"legs": v["legs"]} if a == "reboot" else None) if v["ok"] else v["code"]) for a, v in can.items()}


@dataclass(frozen=True)
class HelloView:
    """What one session says in hello: the wire's own keys (robot, rate, mode, modes, readiness, scene, power, paused, k, build), this
    machine's identity (kind, rig, spec, device), the machine_hello part (ratio, home, safety, balance) and `extra` (a simulation's `sim`, nothing else): the one builder both sessions hand to hello_of."""

    robot: dict
    frame_hz: int
    ctrl_hz: float
    mode: str
    modes: list
    readiness: Mapping[str, object]
    scene: str
    power: str
    paused: bool
    k: float
    build: str | None
    kind: str
    rig: str
    spec: str
    device: str | None
    ratio: float
    home: list
    safety: object
    balance: dict
    extra: dict = field(default_factory=dict)


def hello_of(v: HelloView) -> dict:
    """hwc/1's hello for `v` (wire.hello's required keys) and the machine's keys (identity, machine_hello); `v.extra` on top."""
    return wire.hello(
        v.robot,
        rate={"frame_hz": v.frame_hz, "ctrl_hz": v.ctrl_hz},
        mode=v.mode,
        modes=v.modes,
        readiness=v.readiness,
        scene=v.scene,
        power=v.power,
        paused=v.paused,
        k=v.k,
        build=v.build,
        **identity(v.kind, v.rig, v.spec, v.build, v.device),
        **machine_hello(v.ratio, v.home, v.safety, v.balance, v.rig),
        **v.extra,
    )


def envelope(*, t, w, q, pose, mode, paused, k, rt, driver, lease, power_can, machine, board, host, **extra) -> dict:
    """hwc/1's frame for either session: `q` (the joint vector, leg-major: the pages draw it with byLeg, no IK), `pose` (base.pose: where the
    plate is drawn), the machine-wide keys, `host` (the host's block: hostframe.block and the mode keys) and `extra` (`sim`, `legs`, `cal`)."""
    return {
        "type": "frame",
        "t": t,
        "w": w,
        "q": q,
        "base": {"pose": pose},
        "mode": mode,
        "paused": paused,
        "k": k,
        "rt": rt,
        "driver": driver,
        "lease": lease,
        "power_can": power_can,
        "machine": machine,
        "board": board,
        "host": host,
        **extra,
    }
