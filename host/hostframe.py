"""What a hello and a frame say of the machine itself, for any session that has a Host: the simulated one (host/report.py) and the
real one's (host/realframe.py) build their `host` block and the machine-wide part of hello from here, once.

- `block(h, st)`: the frame's `host` keys the real host can report: power, pose, setpoint, crank targets, encoder angles
  and rates, `unreachable`, `lost`, `folded` (host/host.py);
- `machine_hello(...)`: hello's keys about the machine (rpmMax, torqueShare, ratio, scripts, f5Hz, clearWait, home, space, crank, balance);
- `Drawn`/`drawn(plant)`: the target's joint vector (the pages run no IK: they draw a pose from joints), per plant."""

from __future__ import annotations

import hashlib
import json
import weakref
from pathlib import Path

import numpy as np

from balance import joints
from space.platform import Platform

from .firmware import CLEAR_WAIT
from .firmware import TICK as F5_TICK
from . import calib, powerrules, powerview, verbs
from .leasing import LEASE_RENEW_S
from .plan import RPM_MAX, TORQUE_SHARE
from .scripts import SCRIPTS


# the crank angle of pose 0 above the CAD's horizontal (cad/hardware.json): the pages' θ = restDeg − own-sense q (0° horizontal out, 90° up)
REST_DEG = float(json.loads((Path(__file__).resolve().parent.parent / "cad" / "hardware.json").read_text())["crank_rest_deg"])


class Aim:
    """The target's full IK on the host (space/platform.py, not the control loop's crank IK), its branch tracked from call to call (the
    gimbals nearest the last's). Only the rig: a recording's file is made off the plant (host/realrecord.py, in the certify worker)."""

    def __init__(self, rig: dict):
        self._aim = Platform(rig)

    def target(self, pose) -> list | None:
        r = self._aim.solve(pose)
        if not r.ok:  # the way from the last target may be what fails (a flip, out of reach between): from pose 0
            self._aim.reset()
            r = self._aim.solve(pose)
        return joints.rounded(r.q) if r.ok else None  # unreachable: none (the pages keep the last)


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


def block(h, st) -> dict:
    """The frame's host keys of the machine as its host knows it (`st`: the machine's status now)."""
    enc = h.enc
    return {"power": {"state": st.state, "drives": list(st.drives), "fault": st.fault, "clearable": st.clearable},
            "pose": h.measured().tolist(), "setpoint": h.setpoint.tolist(), "qTarget": known(h.q),
            "q": None if enc is None else known(enc.q), "qd": None if enc is None else known(enc.qd),
            "unreachable": h.unreachable, "lost": h.lost, "folded": h.folded}


# what only a running mode has (host/report.py frame: a move's progress, a script, Balance's estimate, Catch, Return, the stream's limit and
# walk, a way out being certified, whose target it is): the real machine runs none yet, so a frame says none (tests/test_real_live.py
# keeps this list to the simulated frame's keys)
MODE_KEYS = frozenset(("move", "targetBy", "script", "est", "catch", "ret", "limit", "walking", "certifying"))


def mode_keys(**v) -> dict:
    """The frame's mode keys, exactly MODE_KEYS (the simulated frame says what its mode has, the real one `no_mode()`: one list)."""
    if v.keys() != MODE_KEYS:
        raise KeyError(f"the frame's mode keys are {sorted(MODE_KEYS)}, not {sorted(v)}")
    return v


def no_mode(**running) -> dict:
    """The mode keys of a frame whose mode has none of them, but for `running` (the real machine's `script`)."""
    return mode_keys(**{**dict(move=None, targetBy=None, script=None, est=None, catch=None, ret=None, limit=None, walking=False,
                               certifying=None), **running})


def machine_hello(ratio, home, safety, balance: dict, scripts=None) -> dict:
    """hello's keys about the machine: the drive's ratio, the rest pose, the motion space's extents and crank bands, Balance's target."""
    return {"rpmMax": RPM_MAX, "torqueShare": TORQUE_SHARE, "ratio": ratio,
            "scripts": {n: s.label for n, s in (SCRIPTS if scripts is None else scripts).items()},
            "f5Hz": round(1 / F5_TICK), "clearWait": CLEAR_WAIT,  # the page's words: the F5 timer; 0x3D to enabled again
            "home": home, "space": safety.extent, "crank": safety.crank, "restDeg": REST_DEG, "balance": balance}


def calibration_info(kind: str, path=None) -> dict | None:
    """hello.machineInfo.calibration before P0's stamps (04 §3): the file, its sha256 and `signed_off`; `rev`, `legacy` null."""
    if kind == "sim":
        return None
    p = Path(path) if path is not None else calib.default_path()
    out = {"path": str(p), "sha256": None, "signed_off": None, "legacy": None, "rev": None}
    if kind == "real" and p.is_file():
        data = p.read_bytes()
        try:
            meta = json.loads(data).get("meta") or {}
        except ValueError:
            meta = {}
        out.update(sha256=hashlib.sha256(data).hexdigest(), signed_off=meta.get("signed_off") is True)
    return out


def identity(kind: str, rig: str, spec: str, build: str | None, device: str | None = None, calib_path=None) -> dict:
    """hello's keys that say which machine this is and what it takes (04 §7.6), the same on every kind."""
    return {"kind": kind, "machine": spec,
            "machineInfo": {"spec": spec, "kind": kind, "rig": rig, "device": device, "build": build,
                            "calibration": calibration_info(kind, calib_path)},
            "verbs": verbs.hello_verbs(kind, rig), "leaseRenewS": LEASE_RENEW_S, "powerWords": dict(powerrules.WORDS)}


def can(host, machine, kind: str, rig: str = "platform", failed=None) -> dict:
    """frame.power_can now (the caller holds the tick's lock on the real machine: Host.reads under it)."""
    return power_can(powerrules.can_all(powerview.view(host, machine, failed=failed, rig=rig), powerrules.Ctx(kind, rig)))


def power_can(can: dict) -> dict:
    """frame.power_can (04 §7.6, D2): null = may; a code = may not (hello.powerWords[code]); reboot, when it may: {legs}."""
    return {a: (({"legs": v["legs"]} if a == "reboot" else None) if v["ok"] else v["code"]) for a, v in can.items()}
