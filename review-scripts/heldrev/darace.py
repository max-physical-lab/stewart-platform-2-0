"""Review probe of batch 6 (never merged): is there a third order of a Stop and a start? On the emulated hub, with the real daemon, a Stop from a second page is fired at chosen
points of a start (host/served/realstart.py, orders.py) and of the loop's stream pass; what went to the daemon is read off the socket in its order, and what the plate did off the
tape. DARACE=race|stand|stall, DARACE_OUT=folder, DARACE_N=rounds a case."""
import json, os, random, signal, struct, threading, time
from pathlib import Path

import numpy as np

from host.session.host import Hold
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, run, until

OUT, WHAT, N = Path(os.environ.get("DARACE_OUT", ".")), os.environ.get("DARACE", "race"), int(os.environ.get("DARACE_N", "2"))
random.seed(6)
DRIVES = {"start_trajectory", "start_recovery", "target"}
STOPS = {"stopScript": {"type": "stopScript"}, "power stop": {"type": "power", "action": "stop"}, "power stop leg": {"type": "power", "action": "stop", "leg": 2}, "mode idle": {"type": "mode", "mode": "idle"}}


def say(row):
    with open(OUT / "darace.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row)[:400], flush=True)


class Tap:
    """The client's socket: every message sent, in the order the daemon gets them."""

    def __init__(self, sock):
        self.sock, self.sent = sock, []

    def sendall(self, data):
        self.sent.append((time.perf_counter(), json.loads(data[5:])["cmd"] if data[4] == 1 else "target"))
        return self.sock.sendall(data)

    def __getattr__(self, name):
        return getattr(self.sock, name)


class Tape:
    def __init__(self):
        self.t, self.q = [], []

    def record_tick(self, t, theta, q, setpoint, stamp, read_q, aim):
        self.q.append(np.degrees(np.asarray(q, float)))
        self.t.append(t)


class Points:
    """`fire` once at the point asked for."""

    def __init__(self, live):
        self.live, self.at, self.fire = live, None, None
        o, c = live.session.runner.orders, live.session.machine.client
        ready, install, started, load, begin, target = o.ready, o.install, o.started, c.load_trajectory, c.begin_rpc, c.send_pose_target

        def ready_(mode):
            self.here("before ready")
            got = ready(mode)
            self.here("after ready")
            return got

        def load_(*a, **k):
            self.here("while the path loads")
            return load(*a, **k)

        def install_(got, go_in):
            self.here("last check passed")

            def go_in_():
                go_in()
                self.here("no Stop pending seen")

            sent = install(got, go_in_)
            self.here("start sent, lock held")
            return sent

        def started_(mode, sent):
            self.here("lock let go, answer awaited")
            r = started(mode, sent)
            self.here("answer in")
            return r

        def target_(*a):
            self.here("a target decided")
            target(*a)
            self.here("a target sent")

        o.ready, o.install, o.started, c.load_trajectory, c.send_pose_target = ready_, install_, started_, load_, target_

    def here(self, name):
        if self.at == name and (fire := self.fire) is not None:
            self.fire = None
            fire()


START = ["before ready", "while the path loads", "after ready", "last check passed", "no Stop pending seen", "start sent, lock held", "lock let go, answer awaited", "answer in"]
STREAM = ["a target decided", "a target sent"]


async def stands(live, s=0.06, timeout=60):
    def still():
        r = live.session.runner
        with r.lock:
            t = list(live.session.host.ticks)
        last = [x for u, x in t if u >= t[-1][0] - s] if t else []
        return len(last) > 2 and all(np.array_equal(x, last[-1]) for x in last)

    await until(still, timeout)


def link(live):
    return live.session.clock.now()


async def sleep_link(live, s):
    end = link(live) + s
    await until(lambda: link(live) >= end, 60)


async def race():
    async with emu_server(booted=True) as (c, hub, live):
        a, me = await claimed_ws(c, hub)
        b = await c.ws_connect("/ws")
        you = (await next_msg(b, "hello"))["you"]
        await enable_on(a, live, 30)
        await home_on(a, live)
        s = live.session
        home = np.array([float(x) for x in s.ready()[0].home])
        cl = s.machine.client
        tap = cl._sock = Tap(cl._sock)
        pts, n = Points(live), 0
        cases = [("a stream that runs", st, p) for st in STOPS for p in STREAM]
        cases += [(k, st, p) for k in ("stream", "move") for st in STOPS for p in START if not (k == "stream" and "path" in p)]
        for k, st, p in cases * N:
            n += 1
            await enable_on(a, live, 30)
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await until(lambda: isinstance(s.host.mode, Hold) and live.planning is None and live.inbox.empty() and not live.stops.pending(), 60)
            await stands(live)
            up = 3.0 if abs(s.host.setpoint[2] - home[2]) < 1.0 else 0.0
            target = [*home[:2], home[2] + up, *home[3:]]
            first, answers, done = len(tap.sent), [], threading.Event()
            lag = random.choice([0.0, 0.0002, 0.0005, 0.001, 0.002, 0.005, 0.02])

            def fire(st=st, lag=lag):
                def stop():
                    answers.append(live.command(dict(STOPS[st]), page=me if st == "mode idle" else you))  # (a `mode idle` is the leader's)
                    done.set()

                threading.Thread(target=stop, daemon=True).start()
                time.sleep(lag)

            tape = Tape()
            s.runner.set_recording(None, tape)
            began = link(live)
            if k == "a stream that runs":
                for i in range(12):
                    await a.send_str(json.dumps({"type": "stream", "target": [*home[:2], home[2] + (up or 3.0) * (i % 2) + 0.2 * i, *home[3:]]}))
                    for _ in range(8):
                        await next_frame(live)
                    if i == 6:  # (the last target is under way, nothing is in flight: a target sent after the Stop would start a new stream, as it does today)
                        pts.fire, pts.at = fire, p
                        break
            else:
                pts.fire, pts.at = fire, p
                await a.send_str(json.dumps({"type": "move", "target": target, "speed": 0.5} if k == "move" else {"type": "stream", "target": target}))
            try:
                await until(done.is_set, 60)
            except AssertionError:
                say({"n": n, "case": [k, st, p], "lag": lag, "not fired": True, "sent": [x for _, x in tap.sent[first:]][-8:]})
                pts.fire = None
                live.command({"type": "stopScript"}, page=you)
                s.runner.set_recording(None)
                continue
            try:
                await until(lambda: isinstance(s.host.mode, Hold) and live.planning is None and live.inbox.empty() and not live.stops.pending(), 60)
            except AssertionError:
                say({"n": n, "case": [k, st, p], "lag": lag, "no hold": True, "mode": type(s.host.mode).__name__, "planning": live.planning is not None, "inbox": not live.inbox.empty(), "pending": live.stops.pending(), "answers": answers, "sent": [x for _, x in tap.sent[first:]][-8:]})
                live.command({"type": "stopScript"}, page=you)
                s.runner.set_recording(None)
                continue
            held = link(live)
            await sleep_link(live, 0.6)
            s.runner.set_recording(None)
            t, q = np.array(tape.t[: len(tape.q)]), np.array(tape.q[: len(tape.t)])
            late = q[t >= held + 0.2]
            creep = float(np.abs(late - late[-1]).max()) if len(late) else None
            whole = q[t >= began]
            way = float((whole.max(0) - whole.min(0)).max())
            sent = [x for _, x in tap.sent[first:] if x not in ("light", "aux", "q_ref")]
            seq = [x for i, x in enumerate(sent) if i == 0 or x != sent[i - 1]]
            last = max((i for i, x in enumerate(sent) if x in DRIVES), default=-1)
            after = sent[last + 1 :]
            st_now = s.status()
            row = {"n": n, "case": [k, st, p], "lag": lag, "seq": seq[-9:], "drive sent": last >= 0, "hold after it": last < 0 or "hold" in after or "stop" in after, "hold": last < 0 or "hold" in after,
                   "freeze last": after[-1:] == ["freeze_trim"] or "freeze_trim" in after[after.index("hold") if "hold" in after else 0 :], "way deg": round(way, 4), "creep deg": creep, "state": st_now.state,
                   "frozen": bool(s.host.trim_frozen), "trips": s.runner.trips, "started_by": live.started_by, "trial": live.trials.trial is not None, "failed": s.runner.failed}
            row["ok"] = bool(row["hold"] and creep is not None and creep < 1e-3 and row["trips"] == 0 and row["started_by"] is None and row["failed"] is None and (st == "mode idle" or row["frozen"]))
            say(row)
        await a.close()
        await b.close()


async def next_frame(live):
    end = time.monotonic() + 0.03
    await until(lambda: time.monotonic() >= end, 5)


async def stand():
    """A move from a stream that runs but stands: is it let start?"""
    async with emu_server(booted=True) as (c, hub, live):
        a, me = await claimed_ws(c, hub)
        await enable_on(a, live, 30)
        await home_on(a, live)
        s = live.session
        home = np.array([float(x) for x in s.ready()[0].home])
        rng = np.random.default_rng(1)
        for i in range(10 * N):
            wait = [0.3, 0.6, 1.0, 2.0, 4.0][i % 5]
            d = rng.uniform(-1, 1, 6) * [3, 3, 3, 1.5, 1.5, 1.5]
            await a.send_str(json.dumps({"type": "stream", "target": (home + d).tolist()}))
            await until(lambda: type(s.host.mode).__name__ == "Stream", 60)
            await sleep_link(live, wait)
            x0 = s.host.setpoint.copy()
            await sleep_link(live, 0.05)
            x1 = s.host.setpoint.copy()
            await a.send_str(json.dumps({"type": "move", "target": home.tolist(), "speed": 0.5}))
            said = "no answer"
            end = time.monotonic() + 60
            while time.monotonic() < end:
                m = json.loads((await a.receive(60)).data)
                if m.get("type") == "planned" or m.get("type") in ("refused", "error"):
                    said = m.get("type") + (": " + str(m.get("message")) if "message" in m else "")
                    break
            say({"i": i, "wait": wait, "creep in 50 ms": float(np.abs(x1 - x0).max()), "said": said})
            if type(s.host.mode).__name__ == "Stream":
                await a.send_str(json.dumps({"type": "stopScript"}))
            await until(lambda: isinstance(s.host.mode, Hold) and live.planning is None, 120)
        await a.close()


async def stall():
    """The daemon stands still (SIGSTOP) from a point of a start on: what drives once it goes on, and what the hub says."""
    for p in ["while the path loads", "last check passed", "start sent, lock held", "lock let go, answer awaited"]:
        for wall in (0.15, 0.6, 1.6, 4.0):
            for k in ("move", "stream"):
                if k == "stream" and p in ("while the path loads",):
                    continue
                async with emu_server(booted=True) as (c, hub, live):
                    a, me = await claimed_ws(c, hub)
                    await enable_on(a, live, 30)
                    await home_on(a, live)
                    s = live.session
                    await stands(live)
                    home = np.array([float(x) for x in s.ready()[0].home])
                    cl = s.machine.client
                    tap = cl._sock = Tap(cl._sock)
                    pts, pid, went = Points(live), s.machine._proc.proc.pid, threading.Event()

                    def fire():
                        os.kill(pid, signal.SIGSTOP)
                        threading.Timer(wall, lambda: (os.kill(pid, signal.SIGCONT), went.set())).start()

                    tape = Tape()
                    s.runner.set_recording(None, tape)
                    pts.at, pts.fire = p, fire
                    await a.send_str(json.dumps({"type": "move" if k == "move" else "stream", "target": [*home[:2], home[2] + 3.0, *home[3:]], **({"speed": 0.2} if k == "move" else {})}))
                    await until(went.is_set, 60)
                    await sleep_link(live, 0.3)
                    mode, by = type(s.host.mode).__name__, live.started_by
                    n0, t0 = len(tape.q), link(live)
                    await sleep_link(live, 0.5)
                    q = np.array(tape.q[n0:])
                    moved = float((q.max(0) - q.min(0)).max()) if len(q) else None
                    rows = [e for kind in ("daemon_silent", "hold_unanswered", "trajectory_unanswered", "trajectory_refused", "motion_unanswered", "cal_sync_late", "host_died", "motion_abandoned", "hold") for e in s.log.events(kind)]
                    st = s.status()
                    say({"stall": [k, p, wall], "mode": mode, "started_by": by, "moved deg after": moved, "mode then": type(s.host.mode).__name__, "state": st.state, "fault": st.fault, "failed": s.runner.failed, "trips": s.runner.trips,
                         "seq": [x for i, (_, x) in enumerate(tap.sent) if i == 0 or x != tap.sent[i - 1][1]][-8:], "rows": [{k2: v for k2, v in e.items() if k2 in ("event", "kind", "why")} for e in rows][:6],
                         "ok": bool(mode != "Hold" or moved is None or moved < 1e-3)})
                    await a.close()


def test_probe():
    run({"race": race, "stand": stand, "stall": stall}[WHAT](), 5400)
