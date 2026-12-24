"""Review harness (not for main): the Balance on the emulated machine through the hub, the daemon and the board, driven at its fastest and then ended or
disturbed. One process = one hub: `life.py OUT.jsonl CASE...`; a case is `event:azimuth:phase` (swing) or `natural:NAME:seed`."""

from __future__ import annotations

import json
import math
import os
import pathlib
import signal
import sys
import tempfile
import threading
import time
import traceback

import numpy as np

os.environ.setdefault("SP2_NO_JOBDESK", "cloud session: no jobdesk")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from control.balancer import Balancer  # noqa: E402
from host.rtclient.protocol import BOARD_STATES  # noqa: E402
from host.safety.accel import guard_readings  # noqa: E402
from host.served.rtrun import RtRunner  # noqa: E402
from host.session import automodes  # noqa: E402
from host.session.host import Hold  # noqa: E402
from host.session.modes import Balance  # noqa: E402
from kin.tilt import lean  # noqa: E402

FAR, FAST = 150.0, 400.0  # mm, mm/s: an estimate that asks for all of the cone


class Swing:
    """The estimate the law is given: a ball far out on one side, then the other, so the plate turns from edge to edge at the law's full rate."""

    def __init__(self) -> None:
        self.on = self.lost = self.armed = False
        self.az, self.period, self.phase, self.t0 = 0.0, 1.0, "cross", None
        self.fire: float | None = None
        self.event = threading.Event()
        self.at_fire = None  # called on the tick's thread
        self.stall_ms = 0.0
        self.last = 0.0

    def arm(self, az: float, phase: str, at_fire=None) -> None:
        self.az, self.phase, self.at_fire = az, phase, at_fire
        self.t0, self.fire, self.lost, self.stall_ms, self.last = None, None, False, 0.0, 0.0
        self.side, self.turned, self.n = 1.0, 0.0, 0
        self.event.clear()
        self.on = self.armed = True

    def _hit(self, t: float) -> None:
        self.armed, self.fire = False, t
        if self.at_fire is not None:
            self.at_fire()
        self.event.set()

    def given(self, mode: Balance, t: float) -> dict:
        if self.lost:
            return {"ok": False, "bias": np.zeros(2)}
        if self.t0 is None:
            self.t0 = t
        law = mode.policy
        u = np.array([math.cos(self.az), math.sin(self.az)])
        if self.phase == "spin":  # the ball far out, going round: the plate leans to its edge and turns there
            a = self.az + 2 * math.pi * 1.5 * (t - self.t0)
            if self.armed and t - self.t0 > 1.5:
                self._hit(t)
            u = np.array([math.cos(a), math.sin(a)])
            return {"ok": True, "pos": FAR * u, "vel": FAST * u, "bias": np.zeros(2), "sigma": 1.0, "seen": t}
        if self.phase == "flip":  # turned back each time it goes through level at full rate: the most the shaper asks of the crank
            now = float(law.a @ u)
            if (now > 0) != (self.last > 0) and t - self.turned > 0.05:
                self.side, self.turned, self.n = -self.side, t, self.n + 1
                if self.armed and self.n > 12:
                    self._hit(t)
            elif t - self.turned > 1.0:
                self.side, self.turned = -self.side, t
            self.last = now
            s = self.side
            return {"ok": True, "pos": s * FAR * u, "vel": s * FAST * u, "bias": np.zeros(2), "sigma": 1.0, "seen": t}
        half = int((t - self.t0) / (self.period / 2))
        s = 1.0 if half % 2 == 0 else -1.0
        now = float(law.a @ u) * -s  # (the law pulls the ball back: a goes to -s u)
        cap = law.a_cap
        hit = (self.last < 0.0 <= now) if self.phase == "cross" else (self.last < 0.75 * cap <= now)
        if self.armed and t - self.t0 > 1.2 and hit:
            self._hit(t)
        self.last = now
        return {"ok": True, "pos": s * FAR * u, "vel": s * FAST * u, "bias": np.zeros(2), "sigma": 1.0, "seen": t}


SW = Swing()
_given, _call, _forward = Balance._given, Balancer.__call__, RtRunner.forward_mode
LAW: list[tuple] = []


def given(self, t, dt):
    return _given(self, t, dt) if self.ending or not SW.on else SW.given(self, t)


def call(self, t, est):
    pose = _call(self, t, est)
    LAW.append((t, *self.a, *self.x1, *self.w, bool(est["ok"])))
    return pose


def forward(self):
    _forward(self)
    if SW.stall_ms:
        ms, SW.stall_ms = SW.stall_ms, 0.0
        self.clock.sleep(ms * 1e-3)


Balance._given, Balancer.__call__, RtRunner.forward_mode = given, call, forward


class Taps:
    def __init__(self, live) -> None:
        s = live.session
        self.live, self.s, self.tape, self.tel, self.said, self.sent, self.rpc = live, s, [], [], [], [], []
        m = s.machine
        tape0, tel0, out0 = m.on_tape_cb, m.telemetry_cb, live._out

        def on_tape(samples):
            if tape0 is not None:
                tape0(samples)
            for x in samples:
                t = m.host_time(x.link_s)
                if math.isfinite(t):
                    self.tape.append((t, x.q_cmd, x.q_read, x.pose, x.aim_age_ms, x.board_state, x.qok, x.link_s))

        def on_tel(snap):
            if tel0 is not None:
                tel0(snap)
            self.tel.append(
                (
                    s.clock.now(),
                    snap.trips,
                    snap.tripped,
                    snap.gyro_resid_deg,
                    snap.gyro_state,
                    snap.aim_age_ms,
                    snap.stream_expired,
                    snap.engine,
                    snap.board_state,
                    snap.spacing_violations,
                    snap.overruns,
                    snap.jitter_max_ms,
                )
            )

        def out(msg):
            if msg.get("type") in ("error", "refused", "trial", "recorded"):
                self.said.append((s.clock.now(), msg))
            return out0(msg)

        m.on_tape_cb, m.telemetry_cb, live._out = on_tape, on_tel, out
        client = m.client
        send0, rpc0 = client.send_pose_target, client.rpc
        self.mute = False

        def send(pose, ttl):
            if self.mute:
                return None
            self.sent.append((s.clock.now(), tuple(pose)))
            return send0(pose, ttl)

        def rpc(cmd, *a, **kw):
            self.rpc.append((s.clock.now(), cmd))
            return rpc0(cmd, *a, **kw)

        client.send_pose_target, client.rpc = send, rpc

    def clear(self) -> None:
        for x in (self.tape, self.tel, self.said, self.sent, self.rpc, LAW):
            x.clear()


def cranks(ik, poses) -> np.ndarray:
    prev, out = None, []
    for p in poses:
        prev, _ok = ik.reach(np.asarray(p, float), prev=prev)
        out.append(np.degrees(prev))
    return np.array(out)


def lag_of(taps: Taps, ik, t0: float, t1: float) -> dict:
    """How far (deg, worst leg) and how late (ms) the daemon's cranks are behind the poses the law asked for."""
    sent = [(t, p) for t, p in taps.sent if t0 <= t <= t1]
    rows = [(x[0], x[3]) for x in taps.tape if t0 - 0.2 <= x[0] <= t1 + 0.2][::2]
    if len(sent) < 20 or len(rows) < 50:
        return {}
    qs, qd = cranks(ik, [p for _, p in sent]), cranks(ik, [p for _, p in rows])
    ts, td = np.array([t for t, _ in sent]), np.array([t for t, _ in rows])
    best = None
    for d in np.arange(0.0, 0.101, 0.002):
        at = ts + d
        keep = (at >= td[0]) & (at <= td[-1])
        e = np.stack([np.interp(at[keep], td, qd[:, i]) - qs[keep, i] for i in range(6)], 1)
        r = float(np.sqrt((e**2).mean()))
        if best is None or r < best[1]:
            best = (float(d), r, float(np.abs(e).max()))
    e0 = np.stack([np.interp(ts, td, qd[:, i]) - qs[:, i] for i in range(6)], 1)
    return {
        "lag_ms": round(best[0] * 1e3, 1),
        "lag_rms_deg": round(best[1], 3),
        "lag_left_deg": round(best[2], 3),
        "behind_deg": round(float(np.abs(e0).max()), 2),
    }


def measure(taps: Taps, t_ev: float, t_from: float, home: np.ndarray, cap: float) -> dict:
    rows = [x for x in list(taps.tape) if x[0] >= t_from]
    t = np.array([x[0] for x in rows])
    keep = np.r_[True, t[1:] > np.maximum.accumulate(t)[:-1]]
    rows, t = [r for r, k in zip(rows, keep, strict=True) if k], t[keep]
    q = np.array([x[1] for x in rows], float)
    qr = np.array([x[2] for x in rows], float)
    pose = np.array([x[3] for x in rows], float)
    age = np.array([np.nan if x[4] is None else x[4] for x in rows], float)
    # speeds and accelerations on the link's own time, as the daemon's guards take them: host_time() moves its offset while it follows the link's clock
    tl = np.array([x[7] for x in rows])
    moved = np.abs(np.degrees(np.diff(q, axis=0))).max(axis=1)
    vv = moved / np.diff(tl)
    _, acc = guard_readings(list(tl), list(q))
    acc = np.asarray(acc).max(axis=1)
    ta = t[-len(acc) :]
    tilt = np.array([lean([0, 0, 0, *(p[3:5] - home[3:5]), 0]) for p in pose])
    tm = t[1:]
    # (with the board not on, q_cmd is the engine's angle before the trim: a step there is no command)
    # (a step over the jump guard's 2 deg cannot be a command: the engine's angle taken before the trim, once the drives are let go)
    on = np.array([BOARD_STATES.get(x[5]) == "on" for x in rows])
    let_go = np.flatnonzero(moved > 2.0)
    if len(let_go):
        on[let_go[0] + 1 :] = False
    vv = np.where(on[1:] & on[:-1], vv, 0.0)
    acc = np.where((on[2:] & on[1:-1] & on[:-2])[-len(acc) :], acc[-(len(t) - 2) :], 0.0)
    ta = t[-len(acc) :]
    ks = np.degrees(qr)
    w = 12  # ticks: 15 ms, more than a STATUS apart
    vr = np.abs(ks[w:] - ks[:-w]).max(axis=1) / np.maximum(t[w:] - t[:-w], 1e-6)
    at = min(int(np.searchsorted(tm, t_ev)), len(vv) - 1)

    def most(x, where):
        return round(float(np.nanmax(x[where])), 3) if where.any() else None

    out = {
        "v_max": round(float(np.nanmax(vv)), 1),
        "v_at": round(float(vv[at]), 1),
        "a_before": most(acc, ta < t_ev),
        "a_after": most(acc, ta >= t_ev),
        "lean_before": most(tilt, t < t_ev),
        "lean_after": most(tilt, t >= t_ev),
        "cap": round(cap, 3),
        "follow_deg": round(float(np.degrees(np.nanmax(np.abs(q - qr)))), 2),
        "age_max_ms": None if np.isnan(age).all() else round(float(np.nanmax(age)), 1),
        "let_go_ms": round((t[let_go[0] + 1] - t_ev) * 1e3, 1) if len(let_go) else None,
        "gap_max_ms": round(float(np.diff(t).max() * 1e3), 2),
    }
    after = np.flatnonzero((t[w:] >= t_ev) & (vr > 3.0))
    if len(after):
        out["read_rest_ms"] = round((t[w:][after[-1]] - t_ev) * 1e3, 1)
        i0 = int(np.searchsorted(t, t_ev))
        out["read_far_deg"] = round(float(np.abs(ks[i0:] - ks[i0]).max()), 2)
        out["read_end_deg"] = round(float(np.abs(ks[-1] - ks[i0]).max()), 2)
    out["read_v_max"] = round(float(np.nanmax(vr)), 1)
    run, rest = 0, None
    for i in range(at, len(vv)):  # at rest: the first tick after the event from which 60 ticks stand still
        run = run + 1 if vv[i] < 0.3 else 0
        if run >= 60:
            rest = i - 59
            break
    if rest is not None:
        i0 = min(int(np.searchsorted(t, t_ev)), len(t) - 1)
        seg = q[i0 : rest + 1]
        out["rest_ms"] = round((tm[rest] - t_ev) * 1e3, 1)
        out["crank_travel_deg"] = (
            round(float(np.degrees(np.abs(np.diff(seg, axis=0)).sum(axis=0).max())), 2) if len(seg) > 1 else 0.0
        )
        out["tilt_on_deg"] = round(float(np.hypot(*(pose[rest][3:5] - pose[i0][3:5]))), 2)
    return out


def engine_delta(taps: Taps) -> dict:
    es = [x[7] for x in taps.tel if x[7]]
    return {k: es[-1][k] - es[0][k] for k in es[0] if es[-1][k] != es[0][k]} if es else {}


def told(taps: Taps) -> list[str]:
    out = []
    for _, m in list(taps.said):
        if m["type"] == "trial":
            out.append(f"trial ended: {m.get('ended')}")
        elif m["type"] in ("error", "refused"):
            out.append(f"{m['type']}: {m.get('message')}")
    return out[:6]


def wait(pred, secs: float) -> bool:
    end = time.monotonic() + secs
    while not pred():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


class Bench:
    def __init__(self, live, connect) -> None:
        self.live, self.connect, self.s = live, connect, live.session
        self.cl = connect()
        self.taps = Taps(live)

    def now(self) -> float:
        return self.s.clock.now()

    def rest_link(self, secs: float) -> None:
        t0 = self.now()
        assert wait(lambda: self.now() >= t0 + secs, 60 + secs * 40), "the link clock stands"

    def ready(self) -> None:
        """Enabled, at rest, nothing running."""
        from host import client as hc

        SW.on, self.taps.mute = False, False
        if self.live.lease.holder != self.cl.you:
            self.cl.claim()
        wait(lambda: isinstance(self.s.host.mode, Hold), 30)
        self.rest_link(0.5)
        for _ in range(40):
            if self.s.status().state == "on":
                break
            try:
                self.cl.power("enable", 30.0)
            except hc.Refused as e:
                print("enable refused:", e, file=sys.stderr)
            self.rest_link(0.5)
        assert self.s.status().state == "on", (self.s.status().state, self.s.status().fault)

    def start(self, **kw) -> Balance:
        msg = {"type": "mode", "mode": "balance", **kw}
        self.cl.command(msg, until=lambda: isinstance(self.s.host.mode, Balance), timeout=90.0)
        return self.s.host.mode

    def at_base(self, mode) -> None:
        assert wait(lambda: mode.approach is None, 120), "never at home"

    def balance_over(self, secs: float) -> bool:
        return wait(lambda: not isinstance(self.s.host.mode, Balance), secs)


def freeze(pid: int, ms: float) -> None:
    os.kill(pid, signal.SIGSTOP)
    try:
        time.sleep(ms * 1e-3)
    finally:
        os.kill(pid, signal.SIGCONT)


ROWS = """rt_tube_exit rt_tube_overflow rt_stream_expired watchdog_hold hold rt_trip motion_refused motion_unanswered hold_unanswered camera_fault put_down
host_died stop_failed cal_sync_late rt_motion_abandoned motion_abandoned lost gyro_trip""".split()


def rows_now(b: Bench) -> dict:
    return {k: len(b.s.log.events(k)) for k in ROWS}


def common(b: Bench) -> dict:
    tel = list(b.taps.tel)
    now = rows_now(b)
    rows = {k: now[k] - b.rows0.get(k, 0) for k in now if now[k] != b.rows0.get(k, 0)}
    w = [math.hypot(x[5], x[6]) for x in list(LAW)]
    st = b.s.status()
    return {
        "told": told(b.taps),
        "rows": rows,
        "state": st.state,
        "fault": str(getattr(st, "fault", None) or "")[:200],
        "trips": tel[-1][1] - tel[0][1],
        "tripped": b.s.runner.tripped,
        "gyro_resid": max((x[3] for x in tel if x[3] is not None), default=None),
        "gyro_state": sorted({x[4] for x in tel if x[4]}),
        "engine": engine_delta(b.taps),
        "expired": any(x[6] for x in tel),
        "over_spacing": tel[-1][9] - tel[0][9],
        "daemon_jitter_ms": round(max(x[11] for x in tel), 1),
        "law_w_max": round(max(w), 0) if w else None,
    }


def act(b: Bench, event: str, kind: str, ms: float, home: np.ndarray) -> None:
    cl = b.cl
    if event == "stop":
        cl.power("stop")
    elif event == "idle":
        cl.command({"type": "mode", "mode": "idle"})
    elif event == "stopscript":
        cl.command({"type": "stopScript"})
    elif event == "move":
        to = [*map(float, home[:2]), float(home[2]) + 5, *map(float, home[3:])]
        cl.command({"type": "move", "target": to, "speed": 1.0})
    elif event == "park":
        cl.command({"type": "park"})
    elif event == "release":
        cl.command({"type": "power", "action": "release"})
    elif event == "balance":
        cl.command({"type": "mode", "mode": "balance", "secs": 5})
    elif event == "lease":
        cl.close()
    elif kind == "mute":
        b.taps.mute = True
        b.rest_link(ms * 1e-3)
        b.taps.mute = False
    elif kind == "dstall":
        freeze(b.s.machine._proc.proc.pid, ms)
    elif kind == "estall":
        freeze(b.s.emulator.proc.pid, ms)
    elif event == "drive_mute":
        b.s.emulator.command("fault 2 mute")
    elif event == "drive_trip":
        b.s.emulator.command("fault 2 trip")


def swing_case(b: Bench, event: str, az_deg: float, phase: str) -> dict:
    from host import client as hc

    b.ready()
    b.taps.clear()
    b.rows0 = rows_now(b)
    mode = b.start(secs=6.0 if event == "secs" else 60.0)
    b.at_base(mode)
    t_from = b.now()
    law = automodes.limits(mode)
    cap, home = mode.cone.cap_deg, np.asarray(mode.cone.home, float)
    kind, _, arg = event.partition("_")
    ms = float(arg) if arg.isdigit() else 0.0
    at_fire = None
    if kind == "stall":
        at_fire = lambda: setattr(SW, "stall_ms", ms)  # noqa: E731
    elif event == "ball_lost":
        at_fire = lambda: setattr(SW, "lost", True)  # noqa: E731
    elif event == "camera_dead":
        at_fire = lambda: setattr(b.s.runner.sensor, "fault", "RuntimeError: pulled by the review")  # noqa: E731
    SW.arm(math.radians(az_deg), phase, at_fire)
    refused = None
    if event == "secs":
        assert wait(lambda: mode.ending, 120), "never ending"
        t_ev = b.now()
    else:
        assert SW.event.wait(120), "the swing never fired"
        t_ev = SW.fire
        try:
            act(b, event, kind, ms, home)
        except hc.Refused as e:
            refused = str(e)
    goes_on = kind in ("stall", "mute", "dstall", "estall", "none") or refused is not None or event == "ball_lost"
    if goes_on:
        b.rest_link(1.5)
        still_on = isinstance(b.s.host.mode, Balance) and not b.s.host.mode.ending
    else:
        still_on = not b.balance_over(60)
        b.rest_link(1.0)
        if event in ("park", "move", "balance"):
            wait(lambda: b.live.started_by is None, 60)
            b.rest_link(0.5)
    out = {
        "case": f"{event}:{az_deg:g}:{phase}",
        "law": law,
        **measure(b.taps, t_ev, t_from + 0.02, home, cap),
        **lag_of(b.taps, b.s.host.ik, t_from + 0.6, t_ev),
        "still_on": still_on,
        "refused": refused,
        **common(b),
        "rpc": [(round((t - t_ev) * 1e3), c) for t, c in b.taps.rpc if t >= t_ev - 0.005][:6],
    }
    if event == "lease":
        b.cl = b.connect()
    if event == "camera_dead":
        b.s.runner.sensor.fault = b.s.runner.sensor_fault = None
    if event.startswith("drive_"):
        b.s.emulator.command(f"fault 2 {event[6:]} off")
    SW.on = False
    if isinstance(b.s.host.mode, Balance):
        b.cl.command({"type": "mode", "mode": "idle"})
    return out


def sim(b: Bench, action: str, **kw) -> None:
    b.cl.command({"type": "sim", "action": action, **kw})


def ring(rng, lo: float, hi: float) -> list[float]:
    r, a = rng.uniform(lo, hi), rng.uniform(0, 2 * math.pi)
    return [r * math.cos(a), r * math.sin(a)]


def play(b: Bench, name: str, rng, mark) -> None:
    """What happens to the ball in a natural case, from the plate at home on."""
    if name in ("from_park", "from_home"):
        b.rest_link(4.0)
    elif name == "first_sight":
        b.rest_link(1.0)
        for _ in range(4):
            v = rng.uniform(0, 200)
            mark("drop")
            sim(b, "drop", xy=ring(rng, 40, 105), height=15, v=[v, 0.0])
            b.rest_link(1.6)
            sim(b, "remove")
            mark("remove")
            b.rest_link(rng.uniform(0.05, 0.7))
    elif name == "lost_and_back":
        b.rest_link(2.0)
        for k in range(6):
            b.cl.command({"type": "target", "x": 85.0 if k % 2 else -85.0, "y": 0.0})
            b.rest_link(rng.uniform(0.03, 0.15))
            sim(b, "remove")
            mark("remove at full rate")
            b.rest_link(rng.uniform(0.1, 0.9))
            sim(b, "place", xy=ring(rng, 20, 100))
            mark("back")
            b.rest_link(0.7)
    elif name == "targets":
        b.rest_link(2.0)
        for _ in range(20):
            x, y = ring(rng, 50, 95)
            b.cl.command({"type": "target", "x": x, "y": y})
            b.rest_link(rng.uniform(0.1, 0.6))
    elif name == "hand":
        b.rest_link(2.0)
        for _ in range(3):
            xy, end = ring(rng, 50, 100), b.now() + 2.0
            mark("held")
            while b.now() < end:
                b.s.emulator.ball("place", xy=xy)
                time.sleep(0.02)
            mark("let go")
            b.rest_link(1.5)
    elif name == "rail":
        b.rest_link(1.5)
        for _ in range(3):
            for _ in range(2):
                sim(b, "flick")
                mark("flick")
                b.rest_link(0.8)
            sim(b, "place", xy=[30, 0])
            mark("placed again")
            b.rest_link(0.8)
    elif name == "camera_quiet":
        b.rest_link(2.0)
        sensor = b.s.runner.sensor
        poll = sensor.poll
        for k, quiet in enumerate((0.15, 0.4, 0.8, 0.3)):
            b.cl.command({"type": "target", "x": 80.0 if k % 2 else -80.0, "y": 0.0})
            b.rest_link(0.08)
            sensor.poll = lambda: (poll(), [])[1]
            mark(f"camera quiet {quiet}")
            b.rest_link(quiet)
            sensor.poll = poll
            mark("camera back")
            b.rest_link(0.8)


def natural_case(b: Bench, name: str, seed: int) -> dict:
    """A ball on the plate, the law's own closed loop."""
    rng = np.random.default_rng(seed)
    b.ready()
    if name == "from_park":
        b.cl.command({"type": "park"}, until=lambda: b.live.started_by is not None, timeout=60)
        wait(lambda: b.live.started_by is None, 90)
        b.rest_link(1.0)
        b.ready()
    if name == "first_sight":
        sim(b, "remove")
    else:
        sim(b, "place", xy=ring(rng, 60, 60))
    b.taps.clear()
    b.rows0 = rows_now(b)
    t_from = b.now()
    test = name.split("-")[1] if name.startswith("test-") else None
    mode = b.start(**({"secs": 60.0} if test is None else {"test": test, "seed": seed}))
    law = automodes.limits(mode)
    cap, home = mode.cone.cap_deg, np.asarray(mode.cone.home, float)
    marks, err = [], None
    try:
        b.at_base(mode)
        if test is None:
            play(b, name, rng, lambda what: marks.append((round(b.now() - t_from, 3), what)))
        else:
            assert b.balance_over(280), "the test never ended"
    except Exception as e:  # noqa: BLE001 a case that breaks is a result
        err = f"{type(e).__name__}: {e}"
        traceback.print_exc()
    t_ev = b.now()
    if isinstance(b.s.host.mode, Balance):
        b.cl.command({"type": "mode", "mode": "idle"})
    b.balance_over(30)
    b.rest_link(0.8)
    out = {"case": f"natural:{name}:{seed}", "law": law, **measure(b.taps, t_ev, t_from + 0.02, home, cap)}
    out |= {"err": err, "marks": marks, **common(b), **lag_of(b.taps, b.s.host.ik, t_from + 0.6, t_ev)}
    for _, msg in list(b.taps.said):
        if msg["type"] == "trial":
            out["trial"] = (msg.get("test") or {}).get("said") or {k: msg.get(k) for k in ("ended", "score") if k in msg}
    return out


def main() -> None:
    os.environ["SP2_STATE_DIR"] = tempfile.mkdtemp(prefix="life-state-")

    from host import client as hc
    from tests import built
    from tests.realws import emu_server, run
    from tests.test_real_client import client_url, off_loop

    out, cases = pathlib.Path(sys.argv[1]), sys.argv[2:]
    built.ball_lag_path()

    def drive(live, url) -> None:
        def connect():
            cl = hc.Client(url)
            cl.claim(30.0)
            return cl

        live.stage_max = "S2"
        b = Bench(live, connect)
        assert wait(lambda: live.session.report()["camera"]["state"] == "live", 60)
        with out.open("a") as f:
            for c in cases:
                t0 = time.monotonic()
                try:
                    kind, x, y = c.split(":")
                    row = natural_case(b, x, int(y)) if kind == "natural" else swing_case(b, kind, float(x), y)
                except Exception as e:  # noqa: BLE001 a case that breaks is a result
                    traceback.print_exc()
                    row = {"case": c, "broken": f"{type(e).__name__}: {e}", "state": live.session.status().state}
                    row["told"] = told(b.taps)
                    SW.on = False
                    if isinstance(b.s.host.mode, Balance):
                        b.cl.command({"type": "mode", "mode": "idle"})
                row["wall_s"] = round(time.monotonic() - t0, 1)
                f.write(json.dumps(row, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)) + "\n")
                f.flush()
        b.cl.close()

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _hub, live):
            await off_loop(drive, live, client_url(c))

    run(go(), 1500)


if __name__ == "__main__":
    main()
