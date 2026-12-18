"""#1327: each drive's encoder read time means the same on both runners, measured by what reads it: the same swing on the emulator, once on the
Python runner and once on sp2-daemon, and the read history (host/link/readhist.py), the run's tape (host/tapes/runlog.py) and the camera's pairing
of a read at an instant (ReadHistory.at through the session's clocks) agree within tolerance (same machine, A/B).

Before #1327 the daemon stamped every valid drive with its telemetry's time and θ 0: the history held a read per telemetry (50/s, the board reads
~100/s of link time), the tape one per tape sample (801 against 98), and the pairing's residual was 20 times the Python runner's (jobs 32449,
32542). Three schedules: at 0.25 the link time runs slower than the wall clock, at 1 with it (the emulator's world may still hold it), and
1 then 0.25 mid-swing (a scale change each side sees at its own instant)."""

from __future__ import annotations

import math
import time

import numpy as np
import pytest

from host.emu.emulator import USB_ONE_WAY
from host.link.readhist import machine_feed
from host.rtclient.machine import RtMachine
from host.served import realrecord
from host.served.realsession import Session
from host.session import machsel
from host.session.host import Follow
from tests.emufix import powered
from tests.rtstub import sp2_daemon_binary

SWING_S = 4.0  # wall s of the swing measured
# the link clock's scale over the swing: (wall s, scale) segments. A change mid-swing is what a min-filtered link offset could lock a bad sample
# from (fw-safety R1 R2): each side reads the clock file at its own instant
SCHEDULES = {"0.25": ((SWING_S, 0.25),), "1": ((SWING_S, 1.0),), "1-to-0.25": ((SWING_S / 2, 1.0), (SWING_S / 2, 0.25))}
TELEMETRY_HZ = 50.0  # the daemon's telemetry, per link s (rtcore rt_loop.rs TELEM_STRIDE: 800 Hz / 16, its loop on link time since #1485)
READ_HZ = (
    100.0  # each drive's encoder reads, per link s (the G474's read_hz: firmware fw_run.c, the emulator's default)
)
REPLY_LATE_MAX = 1e-3  # s: the latest a drive's reply reaches the wire past its tick (host/emu/world.py World._late's tail, 0.2-1 ms)
# the stamp uncertainty the link offset leaves: a min filter, so at most one serial frame plus one read's jitter
STAMP_S = USB_ONE_WAY + REPLY_LATE_MAX
# s the board's `off` (G474 s − the host's tag, a leaky minimum: firmware/g474/core/fw_play.c fw_play_put) may move over the swing on a runner
# whose tags are on the board's clock: its leak (FW_RISE 200 us/s over SWING_S, 0.8 ms) and its latency's spread. A tag on another clock moves
# it by every s that clock gains on link time, whatever the window and however long the emulator holds link time (#1498). Measured on main
# (jobs 33760 under 20 spinners, 33761 unloaded): within 2.4 ms on both runners and every schedule; the clock-mix mutant (the daemon's tag on
# its wall clock) -0.14 to -3.0 s under load in every schedule, and unloaded -1.45 to -3.0 s at [0.25] and [1-to-0.25].
OFF_DRIFT_MAX = 0.01


def _swing(u: float) -> float:
    """The A/B's roll (deg) at u link s into the swing: 0.5 Hz, 0 to 12 deg."""
    return 6 * (1 - math.cos(math.pi * u))


LAG_GRID = np.arange(-0.2, 0.3, 0.0005)  # s of link time the paired reads may lag the angles sent


def _open(runner: str, scale: float, tmp_path, mp: pytest.MonkeyPatch) -> Session:
    """An emulated session on one runner, its link clock at `scale`, its own state and calibration."""
    mp.setenv("SP2_RTCORE", "1" if runner == "daemon" else "0")
    mp.setenv("SP2_STATE_DIR", str(tmp_path / runner / "state"))
    mp.setenv("SP2_CALIBRATION", str(tmp_path / runner / "cal.json"))
    if runner == "daemon":
        sp2_daemon_binary()
    # (its event log kept beside its state: a stop mid-swing is judged on the rt_trip / stop rows, max-physical-lab/stewart-platform-2-0#1505)
    log = str(tmp_path / runner / "events.jsonl")
    return Session.open(machsel.parse("emu"), scale=scale, emu=powered({"seed": 3}), prepare=False, log_path=log)


def _camera(s: Session, segments, feed) -> tuple[np.ndarray, np.ndarray, list[tuple[float, float]], float, set[str]]:
    """The angles a camera reads over the swing and the link time of each instant, the link clock's scale changed as `segments`
    says. Each instant is paired at once, as a camera pairs it (a link time maps on the segment it was asked on: host/base/clock.py
    at_monotonic). And each segment's (wall s, link s) as they passed: the emulator holds link time while its world is starved (the
    clock's cap), so under load a segment's link time falls short of its wall time x scale (#1497: 1.1 of 2.5 s, job 33651). And how far
    the board's `off` moved over the swing (NaN: it read none twice; see OFF_DRIFT_MAX), and every state the machine was in over it."""
    rows: list[np.ndarray] = []
    links: list[float] = []
    walls: list[float] = []
    nows: list[float] = []
    offs: list[float] = []
    states: set[str] = set()
    start = time.monotonic()
    changes = [(start + sum(d for d, _ in segments[: i + 1]), k) for i, (_, k) in enumerate(segments[1:])]
    while (now := time.monotonic()) < start + SWING_S:
        if changes and now >= changes[0][0]:
            s.clock.set_scale(changes.pop(0)[1])
        m = now - 0.05  # (a camera's exposure: a little behind its arrival)
        rows.append(feed.at(np.array([m]))[0][0])
        links.append(float(s.clock.at_monotonic(m)))
        walls.append(now)
        nows.append(float(s.clock.at_monotonic(now)))
        st = s.machine.status()
        offs.append(float(st.off))
        states.add(st.state)
        time.sleep(0.01)
    edges = [start + sum(d for d, _ in segments[:i]) for i in range(len(segments) + 1)]
    at = np.interp(edges, walls, nows)
    spans = [(edges[i + 1] - edges[i], float(at[i + 1] - at[i])) for i in range(len(segments))]
    off = np.array(offs)[np.isfinite(offs)]
    return np.array(rows), np.array(links), spans, float(off[-1] - off[0]) if len(off) >= 2 else math.nan, states


def _crank_dps(s: Session, x0: np.ndarray) -> float:
    """The swing's fastest crank, deg per link s."""
    u = np.linspace(0.0, 2.0, 801)
    q_u = np.array([s.host.ik.solve(x0 + np.array([0, 0, 0, _swing(x), 0, 0])) for x in u])
    return float(np.degrees(np.abs(np.gradient(q_u, u, axis=0))).max())


def _legs(out: dict, run, feed, q: np.ndarray, link: np.ndarray) -> dict:
    """Per leg: the reads the history and the tape kept, the tape's stale share, and the camera pairing's lag behind the angles
    sent and its residual (deg) at the best lag."""
    for leg in range(6):
        ok = np.isfinite(q[:, leg])

        def err(lag: float, leg: int = leg, ok: np.ndarray = ok) -> float:
            d = np.interp(link[ok] - lag, run.tick_t, run.sent[:, leg]) - q[ok, leg]
            return float(np.mean(np.abs(d - d.mean())))

        resid, lag = min((err(L), L) for L in LAG_GRID)
        out["hist"].append(len(feed.hist.t[leg]))
        out["tape"].append(len(run.reads(leg)[0]))
        out["stale"].append(run.stale(leg, skip=0.0))
        out["lag"].append(lag)
        out["resid"].append(math.degrees(resid))
    return out


def _measure(runner: str, schedule: str, tmp_path, mp: pytest.MonkeyPatch) -> dict:
    """The swing's read figures on one runner, its link clock run as SCHEDULES[schedule] says (see _legs)."""
    segments = SCHEDULES[schedule]
    s = _open(runner, segments[0][1], tmp_path, mp)
    try:
        s.clock.sleep(3.0)
        s.drive_power("enable")
        assert s.wait_driving()
        rec = realrecord.ServedRecording(f"ab1327-{runner}-{schedule}", "session", {})
        with s.runner.lock:
            rec.attach(s.host, s.machine, runner=s.runner)
            x0 = np.array(s.host.setpoint, float)
            s.host.mode = Follow(lambda u: x0 + np.array([0, 0, 0, _swing(u), 0, 0]))
        feed = machine_feed(lambda: s)
        feed.start()
        q, link, spans, off_drift, states = _camera(s, segments, feed)
        feed.stop()
        with s.runner.lock:
            rec.detach()
        run = rec.run()
        machine = type(s.machine)
        crank_dps = _crank_dps(s, x0)
    finally:
        s.close()
    out = {"hist": [], "tape": [], "stale": [], "lag": [], "resid": []}
    out |= {
        "link_s": link[-1] - link[0],
        "spans": spans,
        "off_drift": off_drift,
        "states": states,
        "machine": machine,
        "crank_dps": crank_dps,
    }
    return _legs(out, run, feed, q, link)


_SEEN: dict[
    str, tuple[dict, dict]
] = {}  # schedule -> (python, daemon): a run where both tests are selected swings once per schedule


def _ab(schedule: str, tmp_path) -> tuple[dict, dict]:
    if schedule not in _SEEN:
        with pytest.MonkeyPatch.context() as mp:
            _SEEN[schedule] = (_measure("python", schedule, tmp_path, mp), _measure("daemon", schedule, tmp_path, mp))
    return _SEEN[schedule]


def _off(py: dict, rt: dict, within: dict) -> list[str]:
    """Every figure of every leg outside its bound, so one run shows the whole picture (python -> daemon)."""
    return [
        f"leg {leg} {k}: {py[k][leg]:.4g} -> {rt[k][leg]:.4g}"
        for k, ok in within.items()
        for leg in range(6)
        if not ok(rt[k][leg], py[k][leg])
    ]


@pytest.mark.parametrize("schedule", list(SCHEDULES))
def test_both_runners_read_the_same_swing_alike(schedule, tmp_path):
    """What each read keeps: the count per drive and the tape's stale share, and whose clock each runner's tags are on (the board's
    `off`). The old stamping fails it (tape 3205 against 399 reads, stale 0.264: job 32915); the timing lane judges the pairing
    (test_both_runners_pair_the_swing_alike)."""
    py, rt = _ab(schedule, tmp_path)
    assert (
        rt["machine"] is RtMachine and py["machine"] is not RtMachine
    )  # (each side on its own runner: the A/B compares two)
    # the daemon's read counts are pinned to their own physical rates, not to the Python runner's (it drops reads on a loaded host at scale 1:
    # 281 against 391 on two runs, job 32858): the tape keeps each board read (READ_HZ per link s); the history polls the status, which moves
    # with the telemetry, so it keeps the fewer of the two (at scale 1 half the board's reads: #1480, no pairing loss measured). A stamp per
    # telemetry or per tape sample (the bug) reads 2 to 8 times as many. Both on the link time measured, segment by segment for the
    # history (telemetry and reads both per link s: the daemon's loop runs on link time, #1485): the emulator holds link time under load, and the nominal schedule then names
    # reads the board never made (#1497: 93-105 against 150, job 33651).
    reads = READ_HZ * rt["link_s"]
    rate = {"hist": sum(min(TELEMETRY_HZ, READ_HZ) * link_s for _wall_s, link_s in rt["spans"]), "tape": reads}
    counts = [
        f"leg {leg} {k}: daemon {rt[k][leg]} reads, its rate gives {rate[k]:.0f}"
        for k in ("hist", "tape")
        for leg in range(6)
        if not 0.8 * rate[k] <= rt[k][leg] <= 1.2 * rate[k]
    ]
    off = _off(py, rt, {"stale": lambda r, p: abs(r - p) <= 0.05})
    # One clock (#1485, #1498): each runner's tags on the board's clock, judged by the board itself. The stale share above only shows a
    # clock mix while the daemon's θ is inside its rebase window during the swing, which depends on its spawn time and on how long the
    # emulator holds link time (the mutant red 3 of 6 unloaded and 0 of 5 under load: jobs 33733, 33732); the board's `off` shows it always.
    # NaN: the board's `off` never read twice, so nothing is judged: a failure, not a pass.
    clock = [
        f"{side}: the board's off moved {d['off_drift'] * 1e3:.2f} ms over the swing (its tags are not on the board's clock: > "
        f"{OFF_DRIFT_MAX * 1e3:.0f} ms, or NaN: never read)"
        for side, d in (("python", py), ("daemon", rt))
        if not abs(d["off_drift"]) <= OFF_DRIFT_MAX
    ]
    # A board that leaves on during the swing admits nothing more: its `off` stops, and what was read before is all there is to judge
    # (job 33816: in 2 of 5 runs the clock-mix mutant's `off` moved only 10.5 and 1.4 ms at [1-to-0.25], against -1.44 to -1.49 s in the other 3).
    clock += [
        f"{side}: the machine left on during the swing: {sorted(d['states'])} (why: {tmp_path / side / 'events.jsonl'}, its stop and rt_trip rows)"
        for side, d in (("python", py), ("daemon", rt))
        if d["states"] != {"on"}
    ]
    off += clock  # (one failure shows the whole picture)
    assert not counts + off, "\n".join(counts + off)


@pytest.mark.timing  # a latency claim: the pairing's lag within 3 ms and its residual within STAMP_S of crank travel (a speed: a loaded Linux node read -0.13 to -0.2 s, job 33044)
@pytest.mark.parametrize("schedule", list(SCHEDULES))
def test_both_runners_pair_the_swing_alike(schedule, tmp_path):
    """A camera instant pairs with the angle sent at it alike on both runners: the lag behind the angles sent and the residual at it."""
    py, rt = _ab(schedule, tmp_path)
    off = _off(
        py,
        rt,
        {
            "lag": lambda r, p: abs(r - p) <= 0.003,
            # the residual's slack is the swing's fastest crank speed x STAMP_S, the stamp uncertainty the link offset leaves (14.6 deg/s x
            # 1.5 ms = 0.022 deg at the home pose): the daemon's varied to 0.0079 deg on one of four runs (job 32956), the old stamping's is
            # 2-3 deg (job 32915)
            "resid": lambda r, p: r <= 3 * p + rt["crank_dps"] * STAMP_S,
        },
    )
    assert not off, "\n".join(off)
