"""The zeros check: one trusted camera still, which writes the zeros from the camera (the calibration rewrite, phase 2).

The zeros state is in the calibration file (`zeros`, host/rules/zeros.py): trusted(vision, rev) when the camera verified them, doubted
(reason, legs, rev, pose_deg) otherwise. Enable and status read that state and nothing else. The still is taken by the hub itself (the vision
thread: visioncal's `zerocheck` job; nothing waits for a person). The camera is the absolute authority for the crank angles: a check with doubted
zeros takes one trusted still at rest, and writes every leg's whole turn and fraction from it, trusted by the same commit (host/calrun/rezero.py).
No encoder agreement gates it: the still's own quality (host/camera/visioncal.py one()) decides whether it counts. The re-zero's own preconditions
stand: the legs at rest for ORIGIN, and each reading the camera's angle back after it (host/calrun/rezero.py).

Safety (Enable's whole-turn bound): SAFE_DEG is a half turn. A crank turn is TURN_DEG (the gearbox, host/link/calmodel). Slip detection (slipguard)
still raises a doubt when a camera row puts a leg a half turn off its encoder; the doubt is cleared by the next camera write, never by a veto on it.

Without a camera still the zeros stay doubted: the plate IMU only detects (host/calrun/tiltwatch.py), the board's vision calibration is the one truth."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

import numpy as np

from host.base.linkvocab import N
from host.cal import calib as _calib
from host.cal.calstore import CalStore, origin_of
from host.calrun import calreads
from host.calrun.trusted import trusted_still
from host.link.calmodel import TURN_DEG
from host.machine.machine import zeros_refusal
from host.rules import zeros

ACTOR = "host:zerocheck"
RESTORED_UNREAD = "restored encoder reference needs camera verification"
# Slip detection's bound (host/calrun/slipguard.py): a leg a half turn off its encoder is a slipped gear or a wrong camera turn; a correct zero reads
# at most MODEL_ERR_OFF_HOME_DEG (plus noise) off, so the half turn is the midpoint between a correct zero and a whole-turn error.
MODEL_ERR_OFF_HOME_DEG = 4.4
SAFE_DEG = TURN_DEG / 2  # 11.25°
NEAR_HOME_RHO = (
    0.75  # the accepted region of the camera model (docs/geometric-identification.md §7): reported, not gating
)


def owed(z: dict | None, legs) -> list[int]:
    """The legs whose safety a re-zero of `legs` leaves to prove, over the zeros block `z` it replaces: those, plus what a doubted `z` still owed
    (a doubted block that names no legs owes all). A trusted `z` owes nothing more."""
    out = {int(i) for i in legs}
    if z is not None:
        state = zeros.Zeros.from_doc({"zeros": z})
        if state.state != zeros.TRUSTED:
            out |= set(state.legs) if state.legs else set(range(N))
    return sorted(out)


def same_zeros(a, b) -> bool:
    """The two files' `zero` alike: every read is calibrated the same (calibrated = read + zero). Says nothing of the whole turns the board holds:
    a cold boot's are judged by the wait's witnesses (host/served/realturn.py), a restore's in `after_restore`."""
    return a is not None and b is not None and bool(np.allclose(a, b, rtol=0.0, atol=1e-9))


def after_restore(before: dict, doc: dict) -> None:
    """A restore can recover settings. Keep the current verdict on the same encoder reference, or require a new camera check."""
    frame_keys = ("legmap", "sign", "turns", "geom", "geomfit")
    if same_zeros(doc.get("zero"), before.get("zero")) and all(doc.get(key) == before.get(key) for key in frame_keys):
        if "zeros" in before:
            doc["zeros"] = before["zeros"]
        else:
            doc.pop("zeros", None)
        return
    doc["zeros"] = zeros.Zeros(zeros.DOUBTED, reason=RESTORED_UNREAD, rev=int(doc.get("rev", 0)) + 1).to_doc()


def flags(z: dict | None) -> str | None:
    """The machine's refusal for the file's zeros block: None when trusted, else the doubted reason and the one remedy. A zero is trusted (a camera
    verified it) or doubted: there is no third state."""
    return zeros.Zeros.from_doc({"zeros": z}).refusal()


def pending(doc: dict) -> dict | None:
    """The zeros block while its state is doubted (a still may verify it), or None: nothing to check."""
    z = doc.get("zeros")
    return z if isinstance(z, dict) and zeros.Zeros.from_doc(doc).state == zeros.DOUBTED else None


class _Reader(Protocol):
    """What restore_flags reads a file's zeros from: a calibration store, or a fake of one (tests)."""

    def read(self) -> dict[str, Any]: ...


def restore_flags(machine, store_of: Callable[[], _Reader]) -> None:
    """At open: the machine's refusal from the file's zeros state (a restart does not forget a doubted zero). A file that cannot be read leaves
    the zeros refused: they are not known to be trusted."""
    # a doubt read from the file ends the turns-proven state first (host/rules/zeros.py)
    zeros.end_turns_proven(machine)
    try:
        machine.zeros_unverified = flags(store_of().read().get("zeros"))
    except Exception as e:  # noqa: BLE001 (an unreadable file: the zeros are not known to be trusted)
        machine.zeros_unverified = f"zeros unknown: the calibration file cannot be read ({e})"


def frame_block(live) -> dict:
    m = live.session.machine
    why = zeros_refusal(m.zeros_unverified, m.zeros_injected)
    stage = zeros.trust_of(m)
    if stage is zeros.ZeroTrust.WHOLE_TURNS:
        next_action = "enable, move --target home, stop, then cal vision-apply"
    elif m.zeros_injected is not None:
        next_action = "cal zeros-clear"
    elif stage is zeros.ZeroTrust.UNCONFIRMED:
        next_action = "cal vision-apply"
    else:
        next_action = None
    return {
        "stage": stage,
        "next": next_action,
        "unverified": why is not None,
        "reason": why,
        "injected": m.zeros_injected is not None,
    }


def run(vc) -> dict:
    """The check, on the vision thread: one trusted still taken now, and its camera crank for every leg written as the zeros (camera apply: trusted
    by the same commit, host/calrun/rezero.py). The still's own quality is the only gate. Doubted zeros only: trusted zeros have nothing to check.
    Refused when the machine is not off or stopped (the write needs it, as any re-zero). Never raises."""
    from host.calrun import (
        calwrites,
    )  # lazy: calwrites -> rezero -> this module (zerocheck is imported first by rezero)

    s = vc.live.session
    # a zero check ends the turns-proven state: an older proof does not stand over zeros being checked (host/rules/zeros.py)
    zeros.end_turns_proven(s.machine)
    store = calreads.store(s)
    z = pending(store.read())
    if z is None:
        return {"ok": True, "msg": "no zeros to check"}
    rev = store.rev()  # the file as the check began: a change to it during the still is refused
    try:
        row = trusted_still(vc, "zero check")
    except ValueError as err:
        if vc.stopping():
            return {"ok": False, "rev": z.get("rev"), "msg": f"zero check: {err}"}
        return {
            "ok": False,
            "rev": z.get("rev"),
            "msg": f"zero check: no camera still ({err}): the zeros stay doubted until a camera still verifies them",
        }
    if store.rev() != rev:
        return {
            "ok": False,
            "rev": z.get("rev"),
            "msg": f"the zeros changed since this check (rev {rev}, now {store.rev()}): nothing written",
        }
    e = np.asarray(row["e_deg"], float)
    truth = np.asarray(row["read_deg"], float) + e
    epoch = (
        vc.epoch
    )  # (the Stop count the check was admitted under, visioncal.check_zeros: the write is refused after a Stop)
    try:
        out = calwrites.zero_from_truth(
            s,
            list(range(N)),
            truth.tolist(),
            rev,
            10.0,
            origin_of("zerocheck", verb="zero.check", residual_deg=[round(float(x), 3) for x in e]),
            stops=vc.live.stops,
            epoch=epoch,
        )
    except Exception as err:  # noqa: BLE001 (a refusal, a conflict, a link error: said, nothing else is written)
        return {"ok": False, "rev": z.get("rev"), "msg": f"zero check: {err}"}
    s.turns.confirm(range(N))  # (every leg is the camera's now: any turn doubt the wait holds ends)
    return {
        "ok": True,
        "rev": out["rev"],
        "e_deg": [round(float(x), 3) for x in e],
        "msg": f"zeros written from the camera and trusted (rev {out['rev']})",
    }


def mark_unsafe(store: CalStore, e, why: str) -> dict:
    """The zeros doubted by a slip (host/calrun/slipguard.py: a leg slipped past its encoder): every leg owed again (no legs named), the reason
    kept, and the pose the zeros were taken at kept for the next camera still."""

    def fn(doc: dict) -> None:
        raw = doc.get("zeros")
        z: dict[str, Any] = raw if isinstance(raw, dict) else {}
        pose = z.get("pose_deg")
        doc["zeros"] = zeros.Zeros(
            zeros.DOUBTED,
            reason=why,
            rev=z.get("rev", doc.get("rev")),
            pose_deg=None if pose is None else tuple(float(x) for x in pose),
        ).to_doc()

    return store.update(ACTOR, f"zeros unsafe: {why}", fn, origin=origin_of("slipguard"))


def owe(s, why: str, hold: Callable[[str], None] | None = None) -> None:
    """Every leg's zeros doubted until a camera still verifies them (the zero tilt watch doubts them, host/calrun/tiltwatch.py): the machine refuses at
    once, then the file's state, so a restart refuses too."""
    with s.runner.lock:
        # a tilt doubt ends the turns-proven state before it is set (host/rules/zeros.py)
        zeros.end_turns_proven(s.machine)
        s.machine.zeros_unverified = why
    if hold is not None:
        hold(why)
    adopt_rev(s, mark_unsafe(calreads.store(s), (), why))


def adopt_rev(s, doc: dict) -> None:
    """The write moved only the file's rev (its `zeros` block): the session's memory takes it, so the rev a page or CLI read from the file is the
    rev the camera re-zero compares against. Skipped when a publish moved the memory meanwhile (that writer adopted the file's own rev)."""
    # new zeros: what was proven about the old ones stands no more (host/rules/zeros.py)
    zeros.end_turns_proven(s.machine)
    with s.runner.lock:
        if s.calib.rev == doc["rev"] - 1:
            s.calib = _calib.adopt(s.calib, doc, s.calib.zero)
