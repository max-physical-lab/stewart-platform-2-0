"""The turns-proven state (host/rules/zeros.py, #1030) on the rtcore machine: a camera still at rest that puts every leg under SAFE_DEG proves the
whole turns, not the fraction. While the zeros stay doubted it admits Enable and a move home at the speed cap, and nothing else. It ends on a
trip, a relabel under drive, an observed power or link loss, a zero commit, a motion outside the allow-list, every power command but Enable
(RtMachine.power, RtMachine.motor_power), a new origin or calibration (RtMachine.origin, RtMachine.set_calib), and every zero check
(zerocheck.run). The Python machine never takes it (test_the_python_machine_never_takes_the_state); no other test here
depends on it. Each test names the line its mutant breaks."""

from __future__ import annotations

import contextlib
import math
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base.linkvocab import LinkError, Status
from host.cal import zerogate
from host.calrun import zerocheck
from host.link import wire
from host.link.calmodel import TURN_DEG, Calib
from host.rtclient.env import Binary
from host.rtclient.machine import RtMachine
from host.rules import zeros
from host.safety import continuity as c
from host.safety import lastpose
from host.safety.accel import GuardTrip
from host.safety.lastpose import Keeper
from host.session import scriptverb, streamverb
from tests.doubtrecorder import DoubtRecorder
from tests.livestub import host_stub, live_stub, session_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock
from tests.rtstub import rt_machine

TRIP = "leg 3 read jumped a turn under drive"
DOUBT = "zeros doubted (test)"
# The REAL rev 2063 residuals at rest (camera minus read, deg): leg 0 at −11.28° sits on the whole-turn write's rounding edge.
REV2063 = [-11.28, 7.77, -3.54, 1.83, -0.67, 6.02]


def _calib() -> Calib:
    return Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6)


def _rt() -> RtMachine:
    """The rtcore machine, unconnected: a command that reaches the link ends at a LinkError, after its own expiry."""
    return rt_machine(_calib(), clock=ManualClock())


def _doubted() -> RtMachine:
    """The rtcore machine with its zeros doubted and its state proven (what a camera still at rest leaves)."""
    m = _rt()
    m.zeros_unverified = DOUBT
    m.zeros_injected = None
    m.turns_proven = True
    return m


def _drive(state: str) -> Callable[[], Status]:
    """A STATUS of drives in `state`, for one test's machine."""
    return lambda: Status(np.zeros(6), np.zeros(6), state=state)


def _keeper(tmp_path: Path, m: RtMachine) -> Keeper:
    m.clock = ManualClock()
    m.calib = _calib()
    m.driven_jumps = (0,) * 6
    path = str(tmp_path / "last_pose.json")
    k = Keeper(cast(Any, m), path)  # the served session hands its machine over untyped too (host/served/realsession.py)
    c.seed_last_pose(path, [0.0] * 6, k.frame(), 1, 0.0, qok=0x3F)
    return k


# ---- the bounds the state rests on ----


def test_the_whole_turn_bounds_hold_with_the_camera_precision():
    """SAFE_DEG (the safety bound, and the rounding edge of every whole-turn write) lies above a correct zero's residual (the tooth slip, the model
    error and the camera's precision p99 at rest) and below a whole-turn error's (a turn less the model error and the precision). Mutant: a camera
    precision of 2.4 breaks the first bound; a SAFE_DEG of 11.5 breaks the equality."""
    assert zerocheck.SAFE_DEG == TURN_DEG / 2
    assert zeros.TOOTH_CRANK_DEG + zerocheck.MODEL_ERR_OFF_HOME_DEG + zeros.CAMERA_PRECISION_DEG < zerocheck.SAFE_DEG
    assert TURN_DEG - zerocheck.MODEL_ERR_OFF_HOME_DEG - zeros.CAMERA_PRECISION_DEG > zerocheck.SAFE_DEG


def test_a_still_proves_the_turns_only_when_every_leg_is_under_the_safety_bound():
    """Mutant: drop the abs (a leg a whole turn the other way would pass)."""
    assert zeros.still_proves_turns([11.2, -11.2, 0.0, 1.0, -0.5, 3.0], zerocheck.SAFE_DEG)
    assert not zeros.still_proves_turns(REV2063, zerocheck.SAFE_DEG)
    assert not zeros.still_proves_turns([0.0, 0.0, 0.0, 0.0, 0.0, -18.1], zerocheck.SAFE_DEG)


def test_observed_power_loss_is_a_supply_drop_or_a_leg_read_drop_and_a_stop_is_not_one():
    """The reads alone (host/rules/zeros.py power_lost). Mutant: count a stop as a loss."""
    assert zeros.power_lost(("on", 0x3F), ("off", 0x3F))
    assert zeros.power_lost(("on", 0x3F), ("on", 0x3E))
    assert not zeros.power_lost(("on", 0x3F), ("stopped", 0x3F))
    assert not zeros.power_lost(("on", 0x3E), ("on", 0x3F))


# ---- the move-home speed cap ----


def test_the_move_home_cap_is_closed_until_the_frame_age_is_measured():
    """Mutant: a cap taken with no frame age (the age read as zero)."""
    assert zeros.home_cap_deg_s(None) is None
    refused = zeros.home_refusal(0.5, None)
    assert refused is not None and "not measured" in refused


def test_the_cap_is_the_ball_over_the_detection_time_and_a_move_home_over_it_is_refused():
    """The cap at a measured frame age: E_DEG over the recovery lease plus the age. Mutants: a cap that drops the age; a
    refusal that lets 1.1 times the cap through."""
    age = 0.05
    cap = zeros.home_cap_deg_s(age)
    assert cap is not None
    assert cap == pytest.approx(zeros.E_DEG / (zeros.RECOVERY_EVIDENCE_MAX_S + age))
    assert zeros.E_DEG == pytest.approx(math.degrees(1.5 / 108.6))
    assert zeros.RECOVERY_EVIDENCE_MAX_S == 0.30
    assert zeros.CAMERA_AGE_BOUND_S == 0.105
    default_cap = zeros.home_cap_deg_s()
    assert default_cap is not None
    assert default_cap * (0.30 + 0.105) == pytest.approx(math.degrees(1.5 / 108.6))
    assert zeros.home_refusal(0.9 * cap, cap) is None
    assert zeros.home_refusal(1.1 * cap, cap) is not None


# ---- Enable, the power commands and the install ----


def test_the_rt_machine_ends_the_state_on_power_commands_but_not_on_enable_or_a_query(monkeypatch):
    """Mutants: no expiry in RtMachine.power or motor_power; an expiry on Enable too (the gate would read the state gone: told == [True] pins the
    order); one on a query. No daemon is connected: each command that ends the state ends at the link (LinkError), after its own expiry."""
    m = _rt()
    m.turns_proven = True
    with pytest.raises(LinkError):
        m.power("release")
    assert m.turns_proven is False
    m.turns_proven = True
    with pytest.raises(LinkError):
        m.motor_power(wire.MPWR_OFF)
    assert m.turns_proven is False
    m.turns_proven = True
    with pytest.raises(LinkError):
        m.motor_power(wire.MPWR_QUERY)
    assert m.turns_proven is True
    m.zeros_unverified = DOUBT
    # Enable is not gated by the zeros (#1559): the daemon's refusal of an Enable with no STATUS is the only one that can follow
    with contextlib.suppress(ValueError):
        m.power("enable")


def test_the_python_machine_never_takes_the_state():
    """The Python machine (frozen; the cut deletes it) carries neither turns-proven field, so the state is never read on it, whatever its zeros
    say; a machine that carries the state but does not admit Enable under it is no different. Mutant: proven() without the capability (the
    Python machine takes the state)."""
    m = MachineStub()
    m.zeros_unverified = DOUBT
    m.zeros_injected = None
    assert zeros.trust_of(m) is zeros.ZeroTrust.UNCONFIRMED
    rt = _doubted()
    rt.admits_turns_proven = False
    assert zeros.trust_of(rt) is zeros.ZeroTrust.UNCONFIRMED
    rt.admits_turns_proven = True
    assert zeros.trust_of(rt) is zeros.ZeroTrust.WHOLE_TURNS


def test_a_motion_outside_the_allow_list_ends_the_state_and_a_move_home_is_held_to_the_cap():
    """Mutants: no expiry on a refused motion (proven_install); no cap check on a move home (home_refusal)."""
    m = _doubted()
    assert zerogate.gate(live_stub(session=session_stub(machine=m)), installing=True) is not None
    assert m.turns_proven is False  # refused, and the state ends
    m.turns_proven = True
    cap = zeros.home_cap_deg_s()
    assert cap is not None
    live = live_stub(session=session_stub(machine=m))
    assert zerogate.gate(live, "move_home", installing=True, rate_deg_s=1.1 * cap) is not None
    assert zerogate.gate(live, "move_home", installing=True, rate_deg_s=0.5 * cap) is None
    assert m.turns_proven is True  # an allowed motion keeps the state


def test_the_install_refuses_a_motion_outside_the_allow_list_under_the_state():
    """Mutant: the install does not ask proven_install (drive_gate's installing branch)."""
    m = _doubted()
    live = live_stub(session=session_stub(machine=m))
    assert zerogate.drive_gate(live, installing=True, action="move") is not None
    assert m.turns_proven is False


def test_home_authorization_follows_the_exact_camera_proof_and_session():
    m = _doubted()
    session = session_stub(machine=m)
    camera_epoch = [4]
    camera = SimpleNamespace(
        recovery_epoch=lambda: camera_epoch[0],
        recovery_evidence=lambda epoch, _age: None if epoch == camera_epoch[0] else "camera gap",
        recovery_deadline=lambda _epoch, _age: 13.0,
    )
    live = live_stub(session=session, vision=camera)
    go = SimpleNamespace()
    zerogate.arm_home_recovery(live, session, go, "move_home")
    assert go.recovery_deadline() == 13.0
    camera_epoch[0] += 1
    assert go.recovery_check() == "camera gap" and go.recovery_deadline() is None
    zerogate.arm_home_recovery(live, session, go, "move_home")
    zeros.end_turns_proven(m)
    zeros.prove_turns_unless_ended(m, True, zeros.turns_epoch(m))
    assert go.recovery_check() == "the camera's whole-turn proof ended" and go.recovery_deadline() is None
    zerogate.arm_home_recovery(live, session, go, "move_home")
    live.session = session_stub(machine=m)
    assert go.recovery_deadline() is None


def test_a_refused_motion_ends_the_state_and_the_doubt_refuses_the_next_motion_too():
    """The state ends, the doubt does not: the zeros stay refused (zeros_unverified), so a motion after the end
    is refused by the install gate as well (host/cal/zerogate.py drive_gate, installing).
    Mutant: an end that clears the doubt."""
    m = _doubted()
    live = live_stub(session=session_stub(machine=m))
    # refused under the state, which ends
    assert zerogate.drive_gate(live, installing=True, action="move") is not None
    assert m.turns_proven is False
    assert m.zeros_unverified == DOUBT
    # refused by the doubt
    assert zerogate.drive_gate(live, installing=True, action="move") is not None


# ---- the keeper's ends and the adopt ----


def test_observed_power_loss_and_a_lost_link_end_the_state_with_no_command(tmp_path: Path, monkeypatch):
    """Mutants: no power watch in housekeep; no link-lost branch in the watch. (An unconnected machine reads its link as lost, "not opened":
    the lost property is held clear until the last step.)"""
    monkeypatch.setattr(RtMachine, "lost", property(lambda self: None))
    m = _doubted()
    assert isinstance(m, zeros.TurnsProvenHolder)
    monkeypatch.setattr(m, "status", _drive("on"))
    k = _keeper(tmp_path, m)
    k.housekeep()  # the reads: on
    assert m.turns_proven is True
    monkeypatch.setattr(m, "status", _drive("off"))  # the supply dropped, with no command
    k.housekeep()
    assert m.turns_proven is False
    m.turns_proven = True
    monkeypatch.setattr(m, "status", _drive("on"))  # on again: nothing was lost
    k.housekeep()
    assert m.turns_proven is True
    monkeypatch.setattr(RtMachine, "lost", property(lambda self: "link down"))  # the drives cannot be seen
    k.housekeep()
    assert m.turns_proven is False


class _Counted:
    """A machine without turns-proven capability, with a mutable STATUS."""

    state = "on"
    qok = wire.QOK_ALL
    rx = 0.0
    jumps = 0
    lost = None
    hold_enable = None

    def status(self) -> Status:
        return Status(np.zeros(6), np.zeros(6), state=self.state)


def test_the_power_watch_never_ends_a_state_a_machine_does_not_carry(tmp_path: Path, monkeypatch):
    """The keeper must not end turns proof after a supply drop on a machine without that capability."""
    ended: list[object] = []
    monkeypatch.setattr(lastpose, "end_turns_proven", lambda m: ended.append(m))
    m = _Counted()
    assert not isinstance(m, zeros.TurnsProvenHolder)
    k = _keeper(tmp_path, cast(Any, m))
    k.housekeep()  # on
    m.state = "off"  # the supply dropped, with no command
    k.housekeep()
    assert ended == []


def test_a_paused_pass_still_sees_a_power_loss_on_a_machine_that_carries_the_state(tmp_path: Path, monkeypatch):
    """Mutant: the paused pass returns before the watch (a power loss while the session waits for a leg's turn is not seen)."""
    monkeypatch.setattr(RtMachine, "lost", property(lambda self: None))
    m = _doubted()
    monkeypatch.setattr(m, "status", _drive("on"))
    k = _keeper(tmp_path, m)
    k.housekeep()  # on: the reference is taken
    assert m.turns_proven is True
    k.paused = True
    monkeypatch.setattr(m, "status", _drive("off"))  # the supply dropped while the session waits
    k.housekeep()
    assert m.turns_proven is False


def test_a_daemon_trip_or_a_relabel_under_drive_ends_the_state_and_a_quiet_tick_does_not(tmp_path: Path):
    """Mutants: no expiry in trip_driven's daemon branch; none in _latch_driven; an unconditional one in trip_driven (the seam's why=None branch,
    which the frozen runner calls every tick: the state would never survive it)."""
    m = _doubted()
    k = _keeper(tmp_path, m)
    k.trip_driven()  # a quiet tick: nothing relabelled
    assert m.turns_proven is True
    m.driven_jumps = (1, 0, 0, 0, 0, 0)  # leg 0 read a whole turn under drive
    with pytest.raises(GuardTrip):
        k.trip_driven()
    assert m.turns_proven is False
    m.turns_proven = True
    k.trip_driven(TRIP)  # the rtcore runner's daemon trip
    assert m.turns_proven is False


def test_a_rezero_commit_ends_the_state(tmp_path: Path):
    """Mutant: no expiry in Keeper.seed (a commit writes new zeros)."""
    m = _doubted()
    k = _keeper(tmp_path, m)
    k.seed(_calib(), rev=2063)
    assert m.turns_proven is False


def test_a_zero_the_session_adopts_ends_the_turns_proven_state():
    """adopt_rev ends the state on its own: its rev check is not reached (the doc's rev is not the next one). Mutant: no expiry in adopt_rev."""
    s = session_stub(machine=_doubted(), calib=_calib())
    zerocheck.adopt_rev(s, {"rev": 9})
    assert s.machine.turns_proven is False


# ---- the zero check and the calibration writes end the state ----


def _zero_check(
    monkeypatch: pytest.MonkeyPatch, machine: RtMachine, still: Callable[[], dict], zero_reads: list[np.ndarray]
) -> dict:
    """zerocheck.run on `machine`, with the camera still (`still`: it may raise, or end the state) and the host zero stubbed: the zero is read
    from `zero_reads` in order, before the still and after it. The pending zeros, the store and the accuracy judge are stubbed (not under test)."""
    reads = iter(zero_reads)
    store = SimpleNamespace(read=lambda: None)
    monkeypatch.setattr(zerocheck, "calreads", SimpleNamespace(store=lambda _session: store))
    monkeypatch.setattr(zerocheck, "pending", lambda _doc: {"rev": 9})
    monkeypatch.setattr(zerocheck, "running_zero", lambda _session: next(reads))
    monkeypatch.setattr(zerocheck, "trusted_still", lambda _vc, _what: still())
    monkeypatch.setattr(zerocheck, "accuracy_refusal", lambda _row, _z, _e, _zero: "not verified")
    session = session_stub(machine=machine, calib=_calib())
    return zerocheck.run(SimpleNamespace(live=live_stub(session=session), stopping=lambda: False))


def test_origin_and_set_calib_end_the_state_even_when_their_rpc_fails():
    """Mutants: no write bracket in RtMachine.origin; none in RtMachine.set_calib (host/rtclient/machine.py).
    A lost reply can follow an applied ORIGIN, so each ends the state before its RPC and after it. No daemon is
    connected here: the RPC fails, and the state must stay ended."""
    m = _rt()
    m.turns_proven = True
    with pytest.raises(LinkError):
        m.origin({0: 1})
    assert m.turns_proven is False
    m.turns_proven = True
    with pytest.raises(ValueError):
        m.set_calib(_calib())  # its config RPC fails, and set_calib raises it as a ValueError
    assert m.turns_proven is False


class _StillDuringRpc(DoubtRecorder):
    """The rtcore machine whose RPC lets a camera still finish during it. The still reads the epoch inside
    the write and tries to prove the turns. `reply_lost` makes the reply lost (a LinkError): the daemon applied the
    command and went quiet. `seen` is the state at each RPC's start; `begun` is the epoch a still reads in flight.
    (Not `lost`: RtMachine.lost is the link-loss property the product reads, host/rtclient/machine.py.)"""

    reply_lost = False
    seen: list[bool]
    begun: int

    def _require_client(self) -> Any:  # no daemon here: the write goes to _call_rpc
        return None

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        self.seen.append(self.turns_proven)
        self.begun = self.turns_epoch
        self.prove_turns(True, self.begun)
        if self.reply_lost:
            raise LinkError("reply lost")
        return ""


def _still_during_rpc() -> _StillDuringRpc:
    m = _StillDuringRpc("/dev/null", _calib(), Binary("env", Path("sp2-daemon"), present=False), clock=ManualClock())
    m.calib_states = []  # the state at each calibration written
    m.seen = []
    return m


def test_a_still_that_finishes_during_origin_does_not_survive_the_turns_it_writes():
    """Mutants: no write bracket in RtMachine.origin (a proof is set in flight); no end after it, so the turns are
    written with a proof standing. The state ends before the RPC, and no proof is set in flight."""
    m = _still_during_rpc()
    m.zeros_unverified = "re-zeroed legs [4]: a camera still must verify them"
    m.turns_proven = True
    m.origin({0: 1})
    assert m.seen == [False] and m.calib_states == [False] and m.turns_proven is False
    assert (
        zerogate.gate(live_stub(session=session_stub(machine=m))) is not None
    )  # the void still does not lift the doubt


def test_a_still_begun_during_origin_is_void_and_one_begun_after_it_proves():
    """Mutants: no end counted when the write returns (a still begun in flight proves after it); the write never
    released (no later still proves)."""
    m = _still_during_rpc()
    m.zeros_unverified = "re-zeroed legs [4]: a camera still must verify them"
    live = live_stub(session=session_stub(machine=m))
    m.origin({0: 1})
    m.prove_turns(True, m.begun)
    assert m.turns_proven is False
    assert zerogate.gate(live) is not None  # the void still does not lift the doubt: motion stays refused
    m.prove_turns(True, m.turns_epoch)
    assert m.turns_proven is True
    assert zerogate.gate(live, "move_home") is None  # a still begun after the write proves the turns


@pytest.mark.parametrize("reply_lost", [False, True], ids=["acknowledged", "reply-lost"])
def test_a_still_that_finishes_during_set_calib_does_not_survive_its_write(reply_lost: bool):
    """Mutants: no write bracket in RtMachine.set_calib (a proof is set in flight); no end after it.
    A lost reply ends the state too: the daemon may have applied the change."""
    m = _still_during_rpc()
    m.reply_lost = reply_lost
    m.turns_proven = True
    new = Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.1,) * 6)
    if reply_lost:
        with pytest.raises(ValueError):
            m.set_calib(new)
        assert m.calib_states == []  # a lost reply writes nothing
    else:
        m.set_calib(new)
        assert m.calib_states == [False]
    assert m.seen and not any(m.seen) and m.turns_proven is False


def test_a_zero_check_that_takes_no_still_ends_the_state(monkeypatch: pytest.MonkeyPatch):
    """Mutant: the state ends only once a still is taken (the end moved below the camera read). With no camera still the zeros stay doubted,
    and an older proof must not stand."""

    def no_still() -> dict:
        raise ValueError("no camera still in time")

    m = _doubted()
    out = _zero_check(monkeypatch, m, no_still, [np.zeros(6)])
    assert out["ok"] is False and "no camera still" in out["msg"]
    assert m.turns_proven is False


@pytest.mark.parametrize(
    ("ends", "writes", "proven"),
    [(False, False, True), (True, False, False), (False, True, False)],
    ids=["clean-still", "end-during-still", "zero-written-during-still"],
)
def test_a_still_proves_the_turns_only_when_no_end_or_zero_write_ran_during_it(
    monkeypatch: pytest.MonkeyPatch, ends: bool, writes: bool, proven: bool
):
    """Mutants: a proof set across an end (the epoch in zerocheck.run, and the check in prove_turns_unless_ended); a proof set though the host zero
    moved while the still was taken (the changed guard). The zero is read before the still and after it; the still may end the state."""
    m = _doubted()

    def still() -> dict:
        if ends:
            zeros.end_turns_proven(m)  # the state ends while the camera takes the still
        return {"e_deg": [0.1] * 6}

    _zero_check(monkeypatch, m, still, [np.zeros(6), np.ones(6) if writes else np.zeros(6)])
    assert m.turns_proven is proven


def test_a_proof_taken_across_an_end_is_void():
    """Mutants: no count in end_turns_proven; no epoch check in prove_turns_unless_ended."""
    m = _doubted()
    stale = zeros.turns_epoch(m)
    zeros.end_turns_proven(m)
    zeros.prove_turns_unless_ended(m, True, stale)
    assert m.turns_proven is False
    zeros.prove_turns_unless_ended(m, True, zeros.turns_epoch(m))
    assert m.turns_proven is True


def test_an_end_and_a_proof_wait_for_the_machines_lock():
    """Review #1030: an end and a proof's set are serialized on the machine's lock, so no end lands between a proof's epoch test and its set, and
    two ends count twice. The test holds the lock: both calls must wait for it. Mutants: no lock in end_turns_proven; no lock in prove_turns."""
    m = _doubted()
    stale = zeros.turns_epoch(m)
    done: list[str] = []

    def end() -> None:
        zeros.end_turns_proven(m)
        done.append("end")

    def prove() -> None:
        zeros.prove_turns_unless_ended(m, True, stale)
        done.append("prove")

    threads = [threading.Thread(target=f, daemon=True) for f in (end, prove)]
    with m.turns_lock:
        for t in threads:
            t.start()
        for t in threads:
            t.join(0.2)
        assert done == []  # both wait for the lock
    for t in threads:
        t.join(5.0)
    assert sorted(done) == ["end", "prove"]
    assert m.turns_epoch == stale + 1  # the one end counted
    assert m.turns_proven is False  # the proof on the stale epoch is void, whichever ran first


def _live_over(m: RtMachine):
    """A live over the rtcore machine `m`: an emulated kind (no stall), no camera, no crank (so a platform).
    Its session has a real Host, in Hold as a fresh one starts, so the host's look (SC6, host/calrun/consistency.py)
    is the real one, asked at rest."""
    return live_stub(session=session_stub(machine=m, host=host_stub()), spec=SimpleNamespace(kind="emu"))


def test_a_driving_call_that_installs_nothing_is_held_to_the_allow_list_too():
    """Review #1030: a running stream's next target and a script's resume drive without an install, so every driving call asks the allow-list
    (drive_gate), not only the install. Mutant: the allow-list only in proven_install (drive_gate's installing branch)."""
    m = _doubted()
    assert zerogate.drive_gate(_live_over(m)) == zeros.proven_refusal("move")
    assert m.turns_proven is False


def test_a_running_streams_next_target_under_the_state_is_refused_and_ends_it():
    """The platform's stream asks the gate before it takes a target (host/session/streamverb.py _platform), running or not. Mutant: the stream
    path without the gate."""
    m = _doubted()
    with pytest.raises(ValueError, match="^stream: "):
        streamverb.stream(_live_over(m), None, {"target": [0.0] * 6})
    assert m.turns_proven is False


def test_a_script_resume_under_the_state_is_refused_and_ends_it():
    """A script's resume drives without an install (host/session/scriptverb.py _pause). Mutant: the resume without the gate."""
    m = _doubted()
    with pytest.raises(ValueError, match="^script resume: "):
        scriptverb.pause(_live_over(m), "resume")
    assert m.turns_proven is False


def test_a_move_home_passes_the_driving_call_and_the_install_holds_it_to_the_cap(monkeypatch: pytest.MonkeyPatch):
    """The move home is the one motion the state admits. The driving call passes it (realmove asks with move_home for the home pose); the install
    holds it to the speed cap: closed until the frame age is measured, open at a cap that a slow rate meets. A refused move home is no motion
    outside the allow-list, so the state stands. Mutant: the install's cap check dropped (a move home at any rate passes)."""
    m = _doubted()
    live = _live_over(m)
    assert zerogate.drive_gate(live, action="move_home") is None
    assert m.turns_proven is True
    monkeypatch.setattr(zerogate, "home_cap_deg_s", lambda: None)
    why = zerogate.drive_gate(live, installing=True, action="move_home", rate_deg_s=0.5)
    assert why is not None and "not measured" in why  # the cap is closed
    assert m.turns_proven is True
    monkeypatch.setattr(zerogate, "home_cap_deg_s", lambda: 1.0)
    assert zerogate.drive_gate(live, installing=True, action="move_home", rate_deg_s=0.5) is None
    assert zerogate.drive_gate(live, installing=True, action="move_home", rate_deg_s=2.0) is not None
