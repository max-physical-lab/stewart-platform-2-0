"""What an old target does, on the emulated machine (the real hub, daemon and board firmware). One case, one emulator, one JSON line.

    uv run --frozen python -B lab/sa.py CASE OUT.json [--secs 10]

CASE (N in link ms):
  delay:N   every balance target reaches the daemon's socket N after the hub worked it out, order kept
  burst:N   once a second the targets of N wait and then reach the socket all at once (a reader that did not read)
  lock:N    once a second another thread holds the client's sending lock for N (the program's own wait)
  cut:N     once in 1.5 s (4 s from 600 up) no target goes out for N; what goes out is fresh
  cam:N     every picture reaches the hub N later than it does
  camgap:N  once in 3 s no picture comes for N
  N:keep    what a limit from the target's making would do: older than 50 ms when it is read: refused; else the 50 ms after receipt as today
  N:cut     the same, and what is taken lasts to 50 ms after its making, not after its receipt
  N:cut60   as cut, to 60 ms after its making
  page      a page's stream: 10 targets each sent 0, 80 and 300 after they were made, then 10 s of silence
Nothing of the program is edited: the cases replace functions in this process."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import tempfile
import threading
import time
from collections import Counter, deque
from pathlib import Path

import numpy as np

sys.path.insert(0, os.getcwd())


LIMIT_S = 0.05
BOARD = ("tgt", "quiet")  # HEALTH: TARGETs dropped late, refused, cut; host silences begun, now, longest ms


def spread(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if not len(x):
        return None
    return {"n": len(x), "min": round(float(x.min()), 1), "median": round(float(np.median(x)), 1), "max": round(float(x.max()), 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case"), ap.add_argument("out"), ap.add_argument("--secs", type=float, default=10.0)
    ap.add_argument("--every", type=float, default=0.0, help="the hub sends a target at most this often, link ms (a slow computer's hub makes far more passes a link second than the machine's)")
    a = ap.parse_args()
    kind, n, form = (a.case.split(":") + ["", ""])[:3]
    assert form in ("", "keep", "cut", "cut60"), a.case
    limit = 0.06 if form == "cut60" else LIMIT_S
    late = float(n or 0) / 1e3
    assert kind in ("delay", "burst", "lock", "cut", "cam", "camgap", "page"), a.case
    d = Path(tempfile.mkdtemp(prefix="sp2-sa-"))
    os.environ["SP2_STATE_DIR"], os.environ["SP2_CALIBRATION"] = str(d), str(d / "calibration.json")

    from control.estimator import BallKF
    from host.rtclient import protocol as proto
    from host.session.basicmodes import Hold
    from host.session.modes import Balance
    from host.session.streammode import Stream
    from tests import built
    from tests.realws import emu_server, enable_on, next_msg, run, until

    built.ball_lag_path()
    out: dict = {"case": a.case}
    armed = threading.Event()
    stop = threading.Event()
    sent: list[tuple] = []  # (worked out, newest picture's exposure, written)
    lost: list[tuple] = []  # the same, never written
    refused: list[tuple] = []  # the same, refused by the form under test
    ticks: list[tuple] = []  # (host time of the tick, aim_age_ms, board_state, the six crank commands)
    pics: list[tuple] = []  # (exposure, taken by the hub, used by the filter)
    cam_state: Counter = Counter()
    said: list[dict] = []
    asked: list[float] = []  # how old a pose is when the hub's sender is called with it, ms

    async def go():
        async with emu_server(booted=True, camera=None if kind == "page" else "emu") as (c, hub, live):
            live.stage_max = "S2"
            s = live.session
            now, link, client = s.clock.now, s.machine, s.machine.client
            ws = await c.ws_connect("/ws")
            me = (await next_msg(ws, "hello"))["you"]
            await ws.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(ws, live, 90)
            tap = link.on_tape_cb

            def tape(samples):
                tap(samples)
                ticks.extend((link.host_time(x.link_s), x.aim_age_ms, x.board_state, *x.q_cmd) for x in samples)

            link.on_tape_cb = tape

            async def listen():
                while True:
                    msg = await ws.receive()
                    if msg.type.name == "TEXT" and (m := json.loads(msg.data)).get("type") in ("trial", "error", "refused"):
                        said.append({k: m.get(k) for k in ("type", "ended", "message") if m.get(k)})

            ear = asyncio.create_task(listen())
            t0 = [math.inf]
            period = 4.0 if kind == "cut" and late >= 0.6 else {"cut": 1.5, "camgap": 3.0}.get(kind, 1.0)

            def window(t):  # inside this second's held stretch, once armed
                return armed.is_set() and t >= t0[0] and (t - t0[0]) % period < late

            send = client.send_pose_target
            made, gave, far, knows = [math.nan], [-math.inf], [], []

            def judged(item):
                """The ttl a target read now goes on with; None: refused."""
                age = now() - item[0]
                if not form or not armed.is_set():
                    return item[3]
                if age > limit:
                    return None
                return item[3] if form == "keep" else max(0.005, min(item[3], limit - age))
            held: deque = deque()
            newest = [math.nan]
            gate = threading.Lock()

            def write(item):
                if kind == "lock" and form:  # (the wait is inside the sender's lock: judged once it is had)
                    with client._tx_lock:
                        if (ttl := judged(item)) is not None:
                            client._sock.sendall(proto.pack_fast_target(proto.KIND_BIN_POSE, tuple(map(float, item[2])), ttl))
                elif (ttl := judged(item)) is not None:
                    send(item[2], ttl)
                (refused if ttl is None else sent).append((item[0], item[1], now()))

            def relay():
                while not stop.is_set():
                    time.sleep(0.0003)
                    t = now()
                    with gate:
                        while held and (t >= held[0][0] + late if kind == "delay" else not window(t)):
                            write(held.popleft())

            def give(pose, ttl):
                t = now()
                if a.every and t - gave[0] < a.every / 1e3:
                    return
                gave[0] = t
                item = (made[0] if math.isfinite(made[0]) else t, newest[0], list(pose), ttl)
                asked.append((t - item[0]) * 1e3)
                if kind == "cut" and window(t):
                    lost.append((t, newest[0], math.nan))
                    return
                with gate:
                    if armed.is_set() and ((kind == "delay" and late > 0) or (kind == "burst" and (window(t) or held))):
                        held.append(item)
                        return
                write(item)

            def hog():
                k = 0
                while not stop.is_set():
                    time.sleep(0.0003)
                    if armed.is_set() and now() >= t0[0] + k * 1.0:
                        k += 1
                        with client._tx_lock:
                            end = now() + late
                            while now() < end and not stop.is_set():
                                time.sleep(0.0003)

            if kind == "page":
                await page_case(ws, s, link)
                ear.cancel()
                await ws.close()
                return
            client.send_pose_target = give
            threading.Thread(target=hog if kind == "lock" else relay, daemon=True).start()
            await until(lambda: s.report()["camera"]["state"] == "live", 60)
            await ws.send_str(json.dumps({"type": "sim", "action": "drop", "xy": [5, 0], "height": 0, "v": [0, 0]}))
            await ws.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": a.secs + 8}))

            def balancing():
                m = s.host.mode
                return isinstance(m, Balance) and m.approach is None and m.ball is not None

            await until(balancing, 90)
            mode = s.host.mode
            margin = mode.loop_margin()
            out["law_allows_ms"], out["law_turn_s"] = round(margin.max_command_age_s * 1e3, 1), round(margin.period_s, 3)
            frame, pose_of = mode.frame, mode.pose
            filters = [id(mode.est)]  # one more each time the mode forgets its ball

            def posed(t, host):
                made[0] = t
                got = pose_of(t, host)
                if id(mode.est) != filters[-1]:
                    filters.append(id(mode.est))
                knows.append(mode.est.x is not None)
                return got

            correct = BallKF._correct

            def looked(f, host):
                newest[0] = f.t
                return frame(f, host)

            def corrected(est, t_meas, xy, blur):
                before = est.t
                x0 = None if est.x is None else est.x.copy()
                r = correct(est, t_meas, xy, blur)
                used = x0 is None or est.x is None or not np.array_equal(x0, est.x)
                pics.append((t_meas, before, used))
                return r

            cam = s.runner.sensor
            source = cam.sensor
            update = source.update
            wait: deque = deque()

            def updated():
                t = now()
                fs = update()
                if kind == "camgap":
                    return [] if window(t) else fs
                if kind == "cam" and armed.is_set():
                    wait.extend((t + late, f) for f in fs)
                    got = []
                    while wait and wait[0][0] <= t:
                        got.append(wait.popleft()[1])
                    return got
                return fs

            t1 = s.host.t
            await until(lambda: s.host.t > t1 + 2.0, 60)
            with s.runner.lock:
                mode.frame, mode.pose, BallKF._correct, source.update = looked, posed, corrected, updated
            await until(lambda: s.host.t > t1 + 2.5, 60)
            board = lambda: next(({k: getattr(m, k, None) for k in BOARD} for _, m in reversed(link.health())), None)
            out["board_before"] = str(board())
            t0[0] = now()
            armed.set()
            if not form and not (kind == "cut" and late >= 0.6):
                await until(lambda: now() > t0[0] + 0.7, 60)  # (a delay that begins is a hole of its own length: not part of the case)
            events0 = len(link.log.events())
            exp0 = link.stats.get("stream_expiries")
            for x in (sent, lost, refused, ticks, pics, asked, knows):
                x.clear()
            w0, l0 = time.monotonic(), now()
            end_at = [None]

            def over():
                if end_at[0] is None and s.host.mode is not mode:
                    end_at[0] = now() - l0
                if s.host.mode is mode and mode.ball is not None:
                    far.append(float(np.hypot(*(mode.ball[1] - mode._goal(now())))))
                cam_state[(s.report()["camera"] or {}).get("state")] += 1
                return end_at[0] is not None or now() > l0 + a.secs

            await until(over, 200)
            end = now()
            out["passes_the_filter_had_a_ball"], out["times_it_forgot"] = round(float(np.mean(knows)), 3) if knows else None, len(filters) - 1
            out["ball_from_its_point_mm"] = spread(far)
            out["stream_expiries"] = [exp0, link.stats.get("stream_expiries")]
            await asyncio.sleep(0.3)
            out["ran_s"] = round(end_at[0] if end_at[0] is not None else now() - l0, 2)
            out["ended_by_itself"] = end_at[0] is not None
            out["link_per_wall"] = round((now() - l0) / (time.monotonic() - w0), 3)
            out["clock_offset_ms"] = None if link._link_off is None else round(link._link_off * 1e3, 3)  # one clock file for both: the offset is all error
            out["mode_after"], out["state_after"] = type(s.host.mode).__name__, s.status().state
            rows = link.log.events()[events0:]
            stop.set()
            await asyncio.sleep(0.4)
            out["said"] = said[-4:]
            out["log_kinds"] = dict(Counter(e["kind"] for e in rows if e["kind"] not in ("health", "esp")))
            out["log_expired"] = [{k: e.get(k) for k in ("total", "new", "aim_age_ms")} for e in rows if e["kind"] == "rt_stream_expired"][:4]
            out["stats"] = {k: v for k, v in link.stats.items() if any(w in k for w in ("expir", "late", "refus", "aim", "tag"))}
            out["board_after"], out["end"] = str(board()), end
            out["camera_seen_as"] = {str(k): v for k, v in cam_state.items()}
            ear.cancel()
            await ws.close()

    async def page_case(ws, s, link):
        home = np.array(s.ready()[0].home, float)
        await ws.send_str(json.dumps({"type": "move", "target": home.tolist(), "speed": 1.0}))
        await until(lambda: not isinstance(s.host.mode, Hold), 60)
        await until(lambda: isinstance(s.host.mode, Hold), 60)
        taken: dict[int, float] = {}
        plain = Stream.set

        def take(self, pose):
            taken.setdefault(round((float(pose[5]) - home[5]) * 1e6), time.monotonic())
            return plain(self, pose)

        Stream.set = take
        k, made = 0, {}
        events0 = len(link.log.events())
        for ms in (0, 80, 300):
            for _ in range(10):
                k += 1
                p = home.copy()
                p[0] += 2 * math.sin(k)
                p[5] += 1e-6 * k
                made[k] = (ms, time.monotonic())
                await asyncio.sleep(ms / 1e3)
                await ws.send_str(json.dumps({"type": "stream", "target": p.tolist(), "ask": k}))
                await asyncio.sleep(0.2)
        await asyncio.sleep(0.5)
        out["page"] = {
            str(ms): {
                "sent": sum(v[0] == ms for v in made.values()),
                "taken": sum(v[0] == ms and i in taken for i, v in made.items()),
                "age_ms": spread([(taken[i] - v[1]) * 1e3 for i, v in made.items() if v[0] == ms and i in taken]),
            }
            for ms in (0, 80, 300)
        }
        ticks.clear()
        l0 = s.clock.now()
        await until(lambda: s.clock.now() > l0 + 10.0, 120)
        age = np.array([x[1] for x in ticks], float)
        out["silent"] = {"mode": type(s.host.mode).__name__, "aim_age_ms": spread(age), "expired": link.stats.get("stream_expired")}
        out["log_kinds"] = dict(Counter(e["kind"] for e in link.log.events()[events0:] if e["kind"] not in ("health", "esp")))
        out["said"] = said[-4:]
        Stream.set = plain

    try:
        run(go(), 270)
        if kind != "page":
            tk = np.array([x[:2] for x in ticks], float)
            ok = np.isfinite(tk).all(1) & (tk[:, 0] <= out.pop("end"))
            t, age = tk[ok, 0], tk[ok, 1]
            out["age_the_record_shows_ms"] = spread(age)
            if not sent:
                out["targets"] = {"written": 0, "refused_by_the_form": len(refused), "not_written": len(lost), "taken_by_a_tick": 0}
                raise SystemExit
            rx = np.unique(np.round(t - age / 1e3, 4))
            rx = rx[np.r_[True, np.diff(rx) > 6e-4]]
            w = np.array(sent, float)
            i = np.searchsorted(w[:, 2], rx + 1e-4) - 1  # the last target written before the tick that took one
            keep = (i >= 0) & (rx > w[0, 2])
            i, rx = i[keep], rx[keep]
            took = np.unique(i)
            origin = (rx - w[i, 0]) * 1e3
            gaps = np.diff(rx) * 1e3
            out["between_targets_taken_ms"], out["targets_a_link_s"] = spread(gaps), round(len(took) / out["ran_s"], 1) if out["ran_s"] else None
            out["age_when_the_hub_sends_ms"] = spread(asked)
            q = np.degrees(np.array([x[3:9] for x in ticks], float)[ok])
            acc = (q[16:] - 2 * q[8:-8] + q[:-16]) / 0.01**2  # over 10 ms each side, 800 Hz ticks
            even = np.abs(t[16:] - t[:-16] - 0.02) < 1e-3
            out["crank_acc_rms_deg_s2"], out["crank_acc_max_deg_s2"] = round(float(np.sqrt(np.nanmean(acc[even] ** 2)))), round(float(np.nanmax(np.abs(acc[even]))))
            out["targets"] = {"written": len(w), "not_written": len(lost), "refused_by_the_form": len(refused), "taken_by_a_tick": len(took), "replaced_before_a_tick": len(w) - len(took)}
            wa = (w[:, 2] - w[:, 0]) * 1e3
            out["written_over_50ms_old"] = int((wa > 50).sum())
            out["taken_over_50ms_old"] = int((origin > 50).sum())
            out["taken_over_law_old"] = int((origin > out["law_allows_ms"]).sum())
            out["age_from_worked_out_ms"] = spread(origin)
            j = np.searchsorted(rx, t + 1e-4) - 1
            out["age_from_worked_out_every_tick_ms"] = spread((t[j >= 0] - w[i, 0][j[j >= 0]]) * 1e3)
            out["age_from_picture_ms"] = spread((rx - w[i, 1]) * 1e3)
            out["stretches_over_50ms_shown"] = int(((age[1:] > 50) & (age[:-1] <= 50)).sum())
            out["pictures"] = {"to_the_filter": len(pics), "not_used": sum(not p[2] for p in pics), "age_at_the_filter_ms": spread([(p[1] - p[0]) * 1e3 for p in pics]), "age_of_used_ms": spread([(p[1] - p[0]) * 1e3 for p in pics if p[2]]), "age_of_not_used_ms": spread([(p[1] - p[0]) * 1e3 for p in pics if not p[2]])}
    except SystemExit:
        pass
    except BaseException as e:  # noqa: BLE001 a case that failed is a line too
        out["failed"] = f"{type(e).__name__}: {str(e)[:600]}"
        Path(a.out).write_text(json.dumps(out) + "\n")
        raise
    Path(a.out).write_text(json.dumps(out) + "\n")
    print(json.dumps(out))


if __name__ == "__main__":
    main()
