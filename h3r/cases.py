"""Replies late, twice, in another order, or of an earlier command or connection: what the daemon and RtMachine make of them.

    uv run --frozen python -B h3r/cases.py CASE [--n N] [--seed S] [--only COMMAND,...] [--disorder NAME,...]

The real C firmware (emulated G474, crude plant) and the real sp2-daemon, with h3r/standin.py on the wire. No clock file is given to the
daemon, so it runs on the wall as on the real machine. The truth is what the board sent and what reached it, at the board's end; the claim is what
RtMachine returned, showed and logged. One JSON line a trial, then a line a summary (`#`)."""

from __future__ import annotations

import argparse
import json
import os
import random
import signal
import statistics as st
import sys
import threading
import time
from collections import Counter
from dataclasses import replace

import numpy as np

sys.path.insert(0, os.getcwd())

from h3r.standin import StandIn  # noqa: E402
from host.base.clock import Clock  # noqa: E402
from host.base.eventlog import EventLog  # noqa: E402
from host.base.linkvocab import LinkError, Unanswered  # noqa: E402
from host.emu.process import launch  # noqa: E402
from host.link import stopnote, wire  # noqa: E402
from host.rtclient.conn import RtRpcRefused  # noqa: E402
from host.rtclient.machine import RtMachine  # noqa: E402
from tests.rtstub import daemon_binary  # noqa: E402

ANSWERS = (wire.Reply, wire.FanState, wire.LightState, wire.MpwrState)
NO_ANSWER = ("reply timeout", "no reply", "link lost", "link offline", "handshake")  # words of an answer that never came
DRIVEN = ("on", "enabling")


def ms(x):
    return None if x is None else round(x * 1e3, 2)


class Bench:
    def __init__(self, seed: int) -> None:
        self.binary = daemon_binary()
        self.emu = launch(seed=seed, plant="crude", booted=True, unpowered=False)
        self.si = StandIn(self.emu.device)
        self.calib = self.emu.calib
        self.m: RtMachine | None = None
        self.rng = random.Random(seed)
        self.watch = None
        self._stop = threading.Event()
        threading.Thread(target=self._sample, name="sampler", daemon=True).start()

    def open(self, **kw) -> RtMachine:
        clock = Clock()
        m = RtMachine(self.si.device, self.calib, self.binary, clock=clock, log=EventLog(clock=clock))
        for k, v in kw.items():
            setattr(m, k, v)
        self.m = m.open()
        return m

    def shut(self, stop=False) -> None:
        m, self.m = self.m, None
        if m is not None:
            m.close(stop=stop)

    def close(self) -> None:
        self._stop.set()
        self.shut()
        self.si.close()
        self.emu.close()

    # -- what the host shows, against what the board last said ------------------------------------------------------------
    def look(self) -> None:
        self.watch = {"n": 0, "back": 0, "back_ms": 0.0, "lag_ms": 0.0, "state_wrong_ms": 0.0, "supply_wrong_ms": 0.0, "last": None, "sw": None, "pw": None}

    def looked(self) -> dict:
        w, self.watch = self.watch, None
        return {k: round(v, 2) for k, v in w.items() if k in ("n", "back", "back_ms", "lag_ms", "state_wrong_ms", "supply_wrong_ms")}

    def _sample(self) -> None:
        while not self._stop.wait(0.0005):
            m, w = self.m, self.watch
            if m is None or w is None:
                continue
            snap = m._snap()
            t = time.monotonic()
            true_now, true_state, true_supply = self.si.now, self.si.state, self.si.supply
            if snap is None or true_now is None:
                continue
            w["n"] += 1
            now, up = snap.board_now_s, snap.link_up
            if up and now == now:
                if w["last"] is not None and now < w["last"] - 1e-9:
                    w["back"] += 1
                    w["back_ms"] = max(w["back_ms"], (w["last"] - now) * 1e3)
                w["last"] = now
                w["lag_ms"] = max(w["lag_ms"], (true_now - now) * 1e3)
            for key, out, wrong in (("sw", "state_wrong_ms", up and snap.board_state != true_state), ("pw", "supply_wrong_ms", m.motor_supply() not in (None, true_supply))):
                if not wrong:
                    w[key] = None
                elif w[key] is None:
                    w[key] = t
                else:
                    w[out] = max(w[out], (t - w[key]) * 1e3)

    # -- moving the machine to a state -------------------------------------------------------------------------------------
    def until(self, pred, s: float) -> bool:
        end = time.monotonic() + s
        while time.monotonic() < end:
            if pred():
                return True
            time.sleep(0.002)
        return bool(pred())

    def to(self, want: str, s: float = 12.0) -> float | None:
        """The ordinary commands to `want`; how long it took, None: not within `s`. The board is given 0.35 s to finish what it carries out."""
        t0, asked = time.monotonic(), 0.0
        if self.si.state == want and self.m.lost is None:
            time.sleep(0.05)
        while time.monotonic() - t0 < s:
            m, now = self.m, self.si.state
            if m.lost is None and now == want and m.status().state == want and m.qok == wire.QOK_ALL:
                took = time.monotonic() - t0
                if took > 0.06:
                    time.sleep(0.35)
                return took
            if m.lost is None and time.monotonic() - asked > 0.3:
                asked = time.monotonic()
                try:
                    if self.si.supply == "off":
                        m.motor_power(wire.MPWR_ON)
                    elif now in DRIVEN and want != "on":
                        m.power("stop")
                    elif want == "off" and now in ("stopped", "fault"):
                        m.power("release")
                    elif want in ("on", "stopped") and now in ("off", "stopped"):
                        m.power("enable")
                    elif now == "fault":
                        m.power("clear")
                    elif now == "off" and m.qok != wire.QOK_ALL:
                        m.power("reboot", next(i for i in range(6) if not m.qok >> i & 1))
                except (ValueError, LinkError):
                    pass
            time.sleep(0.005)
        return None


# -- one command under one disorder -----------------------------------------------------------------------------------------------
def power(action):
    return lambda x: isinstance(x, wire.PowerCmd) and x.action == action


def stop_said(b):
    with stopnote.confirmed() as c:
        b.m.power("stop")
        c.wait()


def origin(b):
    b.turns = {0: int(b.m.calib.turns[0]) + (1 if b.rng.random() < 0.5 else -1)}
    b.m.origin(b.turns)


def config(b):
    c = b.m.calib
    b.m.set_calib(replace(c, current_ma=tuple(int(x) + (10 if c.current_ma[0] % 20 else -10) for x in c.current_ma)))


COMMANDS = {
    "enable": ("off", lambda b: b.m.power("enable"), power("enable")),
    "stop": ("on", lambda b: b.m.power("stop"), power("stop")),
    "stop_said": ("on", stop_said, power("stop")),
    "release": ("stopped", lambda b: b.m.power("release"), power("release")),
    "reboot": ("off", lambda b: b.m.power("reboot", 2), power("reboot")),
    "origin": ("off", origin, lambda x: isinstance(x, wire.OriginCmd)),
    "config": ("off", config, lambda x: isinstance(x, wire.ConfigCmd)),
    "resume": ("on", lambda b: b.m.resume_motion(), lambda x: type(x).__name__ == "MotionCmd"),
    "fan": ("off", lambda b: b.m.fan(b.rng.randrange(100, 900)), lambda x: isinstance(x, wire.FanCmd)),
    "light": ("off", lambda b: b.m.light(b.rng.randrange(100, 900)), lambda x: isinstance(x, wire.LightCmd)),
    "supply_off": ("off", lambda b: b.m.motor_power(wire.MPWR_OFF), lambda x: isinstance(x, wire.MpwrCmd) and x.level == wire.MPWR_OFF),
    "supply_on": ("off", lambda b: b.m.motor_power(wire.MPWR_ON), lambda x: isinstance(x, wire.MpwrCmd) and x.level == wire.MPWR_ON),
}
DISORDERS = ("none", "lost", "late200", "late700", "twice", "stall40", "cut", "hold600", "wrong_seq", "forged")


def disorder(b: Bench, name: str, pred) -> None:
    """Sets the stand-in's rules for the next command that `pred` knows."""
    si, target = b.si, set()
    done = []

    def answer(msg) -> bool:
        return isinstance(msg, ANSWERS) and msg.seq in target

    def down(msg, raw, t):
        if not pred(msg) or done:
            return [(0.0, raw)]
        done.append(1)
        target.add(msg.seq)
        if name in ("wrong_seq", "forged"):  # the board never gets the command; an answer is made up
            seq = msg.seq if name == "forged" else (msg.seq - 1) & 0xFFFF
            if isinstance(msg, wire.MpwrCmd):
                made = wire.MpwrState(msg.level == wire.MPWR_ON, 5, 0, seq)
            elif isinstance(msg, wire.FanCmd):
                made = wire.FanState(msg.level, msg.level, msg.level, False, seq)
            elif isinstance(msg, wire.LightCmd):
                made = wire.LightState(msg.level, seq)
            else:
                made = wire.Reply(seq, True, "")
            si.later(0.002, lambda: si._hand(wire.encode(made)))
            return []
        return [(0.0, raw)]

    def up(msg, raw, t):
        if answer(msg):
            if name == "lost":
                return []
            if name in ("late200", "late700"):
                return [(0.2 if name == "late200" else 0.7, raw)]
            if name == "twice":
                return [(0.0, raw), (0.001, raw), (0.3, raw)]
        return [(0.0, raw)]

    def after(msg, t):
        if not pred(msg):
            return
        si.after_down = None
        if name == "stall40":
            si.frozen = True
            si.later(0.040, si.thaw)
        elif name == "cut":  # the PC takes nothing more on this connection
            si.blocked = True
        elif name == "hold600":  # the whole daemon held (a loaded computer), its port open
            pid = b.m._proc.proc.pid
            os.kill(pid, signal.SIGSTOP)
            si.later(0.6, lambda: os.kill(pid, signal.SIGCONT))

    si.down_rule, si.up_rule, si.after_down = down, up, after


def calm(b: Bench) -> None:
    b.si.down_rule = b.si.up_rule = b.si.after_down = None
    b.si.frozen = False


def ask(b: Bench, fn) -> tuple[str, str]:
    """What the host said of the command: ok, refused, unknown (no answer, or the link went), and its words."""
    try:
        fn(b)
        return "ok", ""
    except Unanswered as e:
        return "no answer said", str(e)
    except LinkError as e:
        return "no answer said", str(e)
    except (ValueError, RtRpcRefused) as e:  # (the class a caller reads as the board's refusal, also when no answer came)
        return ("no answer, as a refusal" if any(w in str(e) for w in NO_ANSWER) else "refused"), str(e)


def verdict(said: str, done: bool) -> str:
    if said == "ok":
        return "right" if done else "SAID DONE, WAS NOT"
    if said == "refused":
        return "SAID REFUSED, WAS DONE" if done else "right"
    return f"{said}, was {'done' if done else 'not done'}"


def trial(b: Bench, command: str, how: str, wayout: bool) -> dict:
    pre, fn, pred = COMMANDS[command]
    ready = b.to(pre)
    if ready is None:
        return {"command": command, "disorder": how, "verdict": "NOT READY", "state": b.si.state, "lost": b.m.lost, "fault": b.m.status().fault if b.m.lost is None else None}
    if command == "supply_on" and b.si.supply != "off":
        b.m.motor_power(wire.MPWR_OFF)
        b.until(lambda: b.si.supply == "off", 2.0)
        time.sleep(1.5)
    if command == "resume":  # a host silence first (no TARGET for 0.35 s): the board holds until a MOTION
        b.si.down_rule = lambda msg, raw, t: [] if isinstance(msg, wire.Target) else [(0.0, raw)]
        time.sleep(0.35)
        b.si.down_rule = None
        b.until(lambda: b.m.motion_hold() is not None, 1.0)
    time.sleep(b.rng.uniform(0.0, 0.05))
    t0, rows = time.monotonic(), len(b.m.log.events())
    b.look()
    disorder(b, how, pred)
    said, words = ask(b, fn)
    t1 = time.monotonic()
    time.sleep(max(0.0, t0 + (1.4 if how in ("late700", "cut", "hold600") else 0.7) - time.monotonic()))
    seen = b.looked()
    calm(b)
    sent = [(t, m, ok) for t, m, ok in list(b.si.down) if t >= t0 and pred(m)]
    seqs = {m.seq for _, m, _ in sent[:1]}
    answers = [(t, m) for t, m in list(b.si.up) if t >= t0 and isinstance(m, ANSWERS) and m.seq in seqs]
    done = any(m.ok if isinstance(m, wire.Reply) else True for _, m in answers)
    b.until(lambda: b.m.lost is None, 6.0)
    time.sleep(0.15)
    up = b.m.lost is None
    r = {
        "command": command, "disorder": how, "said": said, "words": words[:120], "after_ms": ms(t1 - t0), "done": done, "sent": len(sent),
        "verdict": verdict(said, done) if sent or said != "ok" else "said ok, nothing sent",
        "end": {"link": up, "said": b.m.status().state, "was": b.si.state, "supply": [b.m.motor_supply(), b.si.supply], "cfg_same": b.m.calib.config().crc == b.si.cfg, "daemon_holds": b.m.holds(b.si.cfg)},
        **seen,
        "log": [f"{e['kind']}:{e.get('cause') or e.get('action') or ''}:{str(e.get('why') or e.get('text') or e.get('reason') or '')[:70]}" for e in b.m.log.events()[rows:] if e["kind"] in ("stop", "stop_failed", "stop_refused", "reply", "no_reply", "rt_link_state", "lost", "reply_unmatched", "reconnect_failed")][:8],
    }
    if wayout:
        a = b.to("off")
        r["way_out_s"] = None if a is None or (c := b.to("on")) is None else round(a + c, 2)
    return r


def matrix(b: Bench, a) -> list[dict]:
    out = []
    names = a.only.split(",") if a.only else list(COMMANDS)
    for command in names:
        for how in a.disorder.split(",") if a.disorder else DISORDERS:
            for k in range(a.n):
                try:
                    r = trial(b, command, how, k == 0)
                except Exception as e:  # noqa: BLE001 the failure is the row
                    calm(b)
                    r = {"command": command, "disorder": how, "verdict": f"ERROR {type(e).__name__}: {e}"}
                out.append(r)
                print(json.dumps(r), flush=True)
    for command in names:
        for how in DISORDERS:
            rows = [r for r in out if r["command"] == command and r["disorder"] == how]
            if rows:
                wrong = [r for r in rows if "end" in r and (r["end"]["said"] != r["end"]["was"] or r["end"]["supply"][0] not in (None, r["end"]["supply"][1]))]
                print(f"# {command:10s} {how:9s} n={len(rows)} {dict(Counter(r['verdict'] for r in rows))} end wrong {len(wrong)} cfg differs {sum(not r['end']['cfg_same'] for r in rows if 'end' in r)} shown older {sum(r.get('back', 0) > 0 for r in rows)} lag max {max((r.get('lag_ms', 0) for r in rows), default=0)} way out {[r['way_out_s'] for r in rows if 'way_out_s' in r]}")
    return out


# -- an earlier connection's frames ----------------------------------------------------------------------------------------------
def kill_at_enable(b: Bench, a) -> None:
    """The host dies just after its Enable went out; the board goes on. The next daemon must stop a board it finds on. `natural`: the board's USB
    queue as it is; `old`: the STATUS from before the Enable comes first (what a deeper buffer holds); `fresh`: nothing old is kept."""
    for how in ("natural", "old", "fresh"):
        rows = []
        for _ in range(a.n):
            if b.m is None:
                b.open()
            if b.to("off") is None:
                print(json.dumps({"case": "kill_at_enable", "how": how, "verdict": "NOT READY", "state": b.si.state})), b.shut()
                continue
            old, pid, d = b.si.raw_status, b.m._proc.proc.pid, b.rng.uniform(0.0, 0.002)

            def gone(msg, t, pid=pid, d=d):
                if isinstance(msg, wire.PowerCmd) and msg.action == "enable":
                    b.si.after_down = None
                    b.si.later(d, lambda: os.kill(pid, signal.SIGKILL))

            b.si.after_down = gone
            t_en = time.monotonic()
            ask(b, lambda b: b.m.power("enable"))
            b.m._proc.proc.wait(2)  # (dead before its client goes: a client's goodbye would stop the board)
            b.shut()
            b.until(lambda: b.si.state == "on", 2.0)
            time.sleep(0.3)
            before = b.si.state
            b.si.old_first, b.si.keeps = ([old] if how == "old" else None), how != "fresh"
            t0 = time.monotonic()
            try:
                b.open()
                why = None
            except LinkError as e:
                why = str(e)
            b.si.keeps = True
            time.sleep(0.7)
            stops = [t for t, m, _ in list(b.si.down) if t > t0 and isinstance(m, wire.PowerCmd) and m.action == "stop"]
            first = next((m.status.state for m in b.si.first if isinstance(m, wire.StatusMsg)), None)
            r = {
                "case": "kill_at_enable", "how": how, "killed_ms_after": ms(d), "board_before": before, "first_status": first, "closed_s": round(t0 - t_en, 2), "stop_sent": bool(stops),
                "board_after": b.si.state, "host_shows": b.m.status().state if b.m else None, "open": why,
                "verdict": "not on: says nothing" if before != "on" else "stopped" if stops and b.si.state == "stopped" else "LEFT ON, NO STOP",
            }
            rows.append(r)
            print(json.dumps(r), flush=True)
        print(f"# kill_at_enable {how}: {dict(Counter(r['verdict'] for r in rows))}; first STATUS {dict(Counter(str(r['first_status']) for r in rows))}")


def stale_on(b: Bench, a) -> None:
    """The PC takes nothing for a moment while the machine is on: the daemon calls the link lost, writes the brake (the board stops) and opens the
    port again. First comes the STATUS from before the brake: "on"."""
    for keeps in (True, False):
        rows = []
        for _ in range(a.n):
            if b.to("on") is None:
                print(json.dumps({"case": "stale_on", "verdict": "NOT READY"}))
                continue
            time.sleep(b.rng.uniform(0.05, 0.15))
            n_ev = len(b.m.log.events())
            b.si.keeps, t0 = keeps, time.monotonic()
            b.look()
            b.si.blocked = True
            b.until(lambda: b.m.lost is not None, 2.0)
            t_lost = time.monotonic()
            back = b.until(lambda: b.m.lost is None, 10.0)
            t_up = time.monotonic()
            ev = b.m.log.events()[n_ev:]
            tries = [str(e.get("why") or e.get("reason")) for e in ev if e["kind"] in ("reconnect_failed", "rt_link_state") and "handshake" in str(e.get("why") or e.get("reason"))]
            stops = [(ms(t - t_lost), ok) for t, m, ok in list(b.si.down) if t > t0 and isinstance(m, wire.PowerCmd) and m.action == "stop"]
            time.sleep(0.1)
            r = {"case": "stale_on", "old_kept": keeps, "link_back": back, "lost_to_up_ms": ms(t_up - t_lost), "opens": sum(t > t0 for t in b.si.opens), "first": [m.status.state for m in b.si.first if isinstance(m, wire.StatusMsg)][:1], "failed_tries": tries[:3], "stops_ms": stops, "end": [b.m.status().state, b.si.state], **b.looked(),
                 "rows": [f"{e['kind']}:{e.get('cause')}:{str(e.get('why'))[:80]}" for e in ev if e["kind"].startswith("stop")]}
            rows.append(r)
            print(json.dumps(r), flush=True)
        b.si.keeps = True
        up = sorted(r["lost_to_up_ms"] for r in rows if r["link_back"])
        if up:
            print(f"# stale_on old kept {keeps}: n={len(rows)} back {len(up)} lost to up ms median {st.median(up)} max {up[-1]}; with a refused startup stop {sum(any('startup stop' in x for x in r['failed_tries']) for r in rows)}")


def owed_stop(b: Bench, a) -> None:
    """The link is lost while the machine is on and neither the brake nor any Stop reaches the board (its receive is deaf); Stop is pressed meanwhile. After the
    reconnect the board must be stopped. `as_kept`: the board's queue; `old_off`: an older STATUS, from when it was off, comes first."""
    for how in ("as_kept", "old_off"):
        rows = []
        for _ in range(a.n):
            if b.to("off") is None:
                continue
            old = b.si.raw_status
            if b.to("on") is None:
                continue
            t0 = time.monotonic()
            b.si.down_rule = lambda msg, raw, t: [] if isinstance(msg, wire.PowerCmd) and msg.action == "stop" else [(0.0, raw)]
            if how == "old_off":
                b.si.old_first = [old]
            b.si.blocked = True
            b.until(lambda: b.m.lost is not None, 2.0)
            said = ask(b, lambda b: b.m.power("stop"))
            b.si.down_rule = None
            b.until(lambda: b.m.lost is None, 10.0)
            t_up = time.monotonic()
            time.sleep(0.6)
            passed = [ms(t - t_up) for t, m, ok in list(b.si.down) if t > t0 and ok and isinstance(m, wire.PowerCmd) and m.action == "stop"]
            r = {"case": "owed_stop", "how": how, "said": said, "first": [m.status.state for m in b.si.first if isinstance(m, wire.StatusMsg)][:1], "stop_reached_ms_after_up": passed, "end": [b.m.status().state, b.si.state],
                 "verdict": "stopped" if b.si.state == "stopped" else "STOP LOST, STILL ON"}
            rows.append(r)
            print(json.dumps(r), flush=True)
            calm(b)
        print(f"# owed_stop {how}: {dict(Counter(r['verdict'] for r in rows))}; first STATUS {dict(Counter(str(r['first']) for r in rows))}")


def origin_cut(b: Bench, a) -> None:
    """The zero is written on the board and the link goes before the answer: is there a way out, by itself, by a new machine with the old calibration
    (a hub restart with no journal), and with the journal's word (`adoptable`)."""
    for state in ("off", "stopped"):
        for _ in range(a.n):
            if b.to(state) is None:
                print(json.dumps({"case": "origin_cut", "state": state, "verdict": "NOT READY"}))
                continue
            old = b.m.calib
            t0 = time.monotonic()
            disorder(b, "cut", COMMANDS["origin"][2])
            said = ask(b, origin)
            calm(b)
            b.calib = b.m.calib
            time.sleep(0.2)
            sent = [m for t, m, ok in list(b.si.down) if t >= t0 and isinstance(m, wire.OriginCmd)]
            new_crc = b.si.cfg
            up = b.until(lambda: b.m.lost is None, 8.0)
            t_up = time.monotonic() - t0
            time.sleep(0.5)
            r = {"case": "origin_cut", "state": state, "said": said, "sent": len(sent), "board_took": new_crc != old.config().crc, "link_back_s": round(t_up, 2) if up else None, "lost": b.m.lost,
                 "board": b.si.state, "zero_after": "old" if b.si.cfg == old.config().crc else "new",
                 "configs": sum(isinstance(m, wire.ConfigCmd) for t, m, ok in list(b.si.down) if t >= t0)}
            if up:
                en = ask(b, lambda b: b.m.power("enable"))
                r["enable"] = en
                rel = ask(b, lambda b: b.m.power("release"))
                time.sleep(0.6)
                r["release"], r["zero_after_release"] = rel, "old" if b.si.cfg == old.config().crc else "new"
                r["way_out_s"] = b.to("on")
            else:
                b.shut()
                try:
                    b.open()
                    r["new_machine"] = "opened"
                    r["new_machine_link"] = b.until(lambda: b.m.lost is None, 4.0)
                    r["new_machine_lost"] = b.m.lost
                except LinkError as e:
                    r["new_machine"] = str(e)[:160]
                if b.m is None or b.m.lost is not None:
                    b.shut()
                    try:
                        b.open(_adoptable=frozenset({b.si.cfg}))
                        r["adoptable"] = b.until(lambda: b.m.lost is None, 4.0)
                        r["adopted"] = b.m.adopt(replace(old, turns=tuple(b.turns.get(i, old.turns[i]) for i in range(6))))
                    except LinkError as e:
                        r["adoptable"] = str(e)[:160]
                r["way_out_s"] = b.to("on") if b.m is not None else None
            print(json.dumps(r), flush=True)
    print("# origin_cut done")


def zero_write(b, a) -> None:
    """The hub's own zero write (host/calrun/rezero.py on a real Session), its ORIGIN's answer lost: what the journal says afterwards, and whether the
    next session (a restarted hub, given what the journal names, as Session.open gives it) gets the board back."""
    from host.cal.calstore import CalStore
    from host.calrun import reconcile, rezero
    from host.session import machsel
    from tests.emufix import crude_session, wait_booted

    pred, made = COMMANDS["origin"][2], []
    real_launch = machsel.launch

    def launched(*x, **k):
        emu = real_launch(*x, **k)
        si = StandIn(emu.device)
        emu.device = si.device
        made.append(si)
        return emu

    machsel.launch = launched
    store_path = os.environ["SP2_CALIBRATION"]
    for state in ("stopped", "off"):
        for how in ("none", "lost", "cut", "hold600"):
            for _ in range(a.n):
                if os.path.exists(store_path):
                    os.unlink(store_path)
                s = crude_session()
                b.si = si = made[-1]
                r = {"case": "zero_write", "state": state, "how": how}
                m2 = None
                try:
                    wait_booted(s)
                    s.calib_path = store_path
                    b.m = m = s.machine
                    if state == "stopped":
                        m.power("enable")
                        s.wait("on", timeout=10)
                        m.power("stop")
                        s.wait("stopped", timeout=10)
                    time.sleep(0.4)
                    old_crc, q0 = si.cfg, si.q.copy()
                    truth = m.status().q + s.calib.zero_error
                    truth[0] += rezero.TURN + 0.02
                    n_ev = len(s.log.events())
                    disorder(b, how, pred)
                    try:
                        rezero.rezero(s, truth, [0])
                        r["said"] = "ok"
                    except Exception as e:  # noqa: BLE001 the words are the result
                        r["said"] = f"{type(e).__name__}: {e}"[:160]
                    calm(b)
                    time.sleep(0.5)
                    store = CalStore(store_path, geom=s.geom)
                    doc = store.read()
                    r |= {"board_took": si.cfg != old_crc, "journal_open": "pending" in doc, "journal_closed_as": (doc.get("last_abort") or {}).get("why"), "rolled_back": (doc.get("last_abort") or {}).get("rolled_back"),
                          "enable_held": m.hold_enable, "link": m.lost, "board": si.state, "host_cfg_same": m.calib.config().crc == si.cfg,
                          "rows": [f"{e['kind']}:{e.get('ok')}:{str(e.get('text'))[:60]}" for e in s.log.events()[n_ev:] if e["kind"] == "reply"]}
                    # a restarted hub on this board
                    calib = s.calib
                    m.close(stop=False)
                    crcs = reconcile.journal_crcs(store, calib)
                    clock = Clock()
                    m2 = RtMachine(si.device, calib, b.binary, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
                    m2.adoptable = crcs
                    m2.open()
                    r["restart_link"] = b.until(lambda: m2.lost is None, 6.0)
                    time.sleep(0.4)
                    r |= {"restart_lost": m2.lost, "restart_board": si.state, "restart_cfg_same": m2.calib.config().crc == si.cfg, "accepts": len(crcs)}
                    if m2.lost is None and "pending" in store.read():
                        out = reconcile.reconcile(m2, store, calib)
                        r["reconciled_cfg_same"] = out.config().crc == si.cfg
                    r["turns_moved"] = round(float((si.q - q0)[0] / rezero.TURN), 2)
                except Exception as e:  # noqa: BLE001 the failure is the row
                    r["error"] = f"{type(e).__name__}: {e}"[:200]
                finally:
                    b.m = None
                    if m2 is not None:
                        m2.close(stop=False)
                    s.close()
                    si.close()
                r["verdict"] = "error" if "error" in r else "LINK NEVER BACK" if not r["restart_link"] else "back"
                print(json.dumps(r), flush=True)
    print("# zero_write done")


def diag_eats(b: Bench, a) -> None:
    """The board's text log is read (`fw log`) near another command. `later`: the log is read whole, the command is asked 0.3 s after it. `before`: the word
    goes out 0 to 3 ms after the command. `zero`: the stand-in closes the word with a zero byte, which the daemon does not (the control)."""
    for when in ("later", "before"):
        for zero in (False, True):
            rows = []
            for k in range(a.n):
                command = ("enable", "release", "origin", "fan", "reboot", "stop")[k % 6]
                pre = {"release": "stopped", "stop": "stopped"}.get(command, "off")
                if b.to(pre) is None:
                    continue
                _, fn, pred = COMMANDS[command]
                b.si.word_zero, got = zero, {}

                def read():
                    try:
                        got["n"] = len(b.m.diag(0.5)["text"])
                    except Exception as e:  # noqa: BLE001 the words are the result
                        got["n"] = str(e)[:80]

                t0 = time.monotonic()
                if when == "later":
                    read()
                    time.sleep(0.3)
                    said, words = ask(b, fn)
                else:
                    th = threading.Thread(target=read)
                    d = b.rng.uniform(0.0, 0.003)
                    b.si.after_down = lambda msg, t, pred=pred, th=th, d=d: (setattr(b.si, "after_down", None), b.si.later(d, th.start)) if pred(msg) else None
                    said, words = ask(b, fn)
                    b.si.after_down = None
                    b.until(lambda: th.ident is not None, 1.0)
                    if th.ident is not None:
                        th.join()
                time.sleep(0.6)
                down = [(t, m) for t, m, ok in list(b.si.down) if t >= t0]
                sent = next(((t, m) for t, m in down if pred(m)), None)
                word = next((t for t, m in down if m == "LOG!"), None)
                heard = [m for t, m in list(b.si.up) if t >= t0 and sent and isinstance(m, ANSWERS) and m.seq == sent[1].seq]
                r = {"case": "diag_eats", "when": when, "zero_added": zero, "command": command, "word_to_command_ms": ms(sent[0] - word) if sent and word else None, "said": said, "words": words[:100],
                     "board_answered": bool(heard), "text": got.get("n"), "link": b.m.lost, "board": b.si.state,
                     "verdict": ("heard and told" if said in ("ok", "refused") else "HEARD, ANSWER EATEN") if heard else "NEVER REACHED THE BOARD"}
                if not heard or said not in ("ok", "refused"):
                    b.until(lambda: b.m.lost is None, 6.0)
                    r["asked_again"] = ask(b, fn)[0] if b.si.state == pre else f"in {b.si.state} by now"
                rows.append(r)
                print(json.dumps(r), flush=True)
            b.si.word_zero = False
            print(f"# diag_eats {when}, zero {'added' if zero else 'not added'}: n={len(rows)} {dict(Counter((r['command'], r['verdict']) for r in rows))}")


def low_seqs(b: Bench, a) -> None:
    """A new daemon counts its commands from 1 again: answers "ok" to an earlier daemon's commands 1..40 come first at the open; the new daemon's own Enable is
    then lost on its way."""
    for _ in range(a.n):
        if b.m is None:
            b.open()
        b.to("off")
        old = b.si.raw_status
        b.shut()
        time.sleep(0.2)
        b.si.old_first = [wire.encode(wire.Reply(k, True, "")) for k in range(1, 41)] + [old]
        b.open()
        t0 = time.monotonic()
        b.si.down_rule = lambda msg, raw, t: [] if power("enable")(msg) else [(0.0, raw)]
        said = ask(b, lambda b: b.m.power("enable"))
        calm(b)
        seqs = [m.seq for t, m, ok in list(b.si.down) if t >= t0 and power("enable")(m)]
        print(json.dumps({"case": "low_seqs", "said": said, "enable_seq": seqs, "verdict": verdict(said[0], False)}), flush=True)
    print("# low_seqs done")


def supply_race(b: Bench, a) -> None:
    """Two callers ask for the supply while a third switches it: what `motor_supply()` shows against the board."""
    b.to("off")
    b.look()
    on, asked = threading.Event(), [0]

    def loop():
        while not on.is_set():
            try:
                b.m.motor_power(wire.MPWR_QUERY)
                asked[0] += 1
            except (ValueError, LinkError):
                pass

    ts = [threading.Thread(target=loop) for _ in range(2)]
    [t.start() for t in ts]
    n = 0
    for _ in range(a.n):
        for level in (wire.MPWR_OFF, wire.MPWR_ON):
            n += ask(b, lambda b, level=level: b.m.motor_power(level))[0] == "ok"
            time.sleep(1.2)
    on.set()
    [t.join() for t in ts]
    print(f"# supply_race: {n} switches, {asked[0]} questions: {b.looked()}")


# -- frames in another order within one connection (the real link cannot do it) -------------------------------------------------------
def shuffle(b: Bench, a) -> None:
    for tau, dup in ((0.0, 0.0), (0.002, 0.1), (0.010, 0.1), (0.030, 0.1)):
        rows, moved_after = [], 0

        def up(msg, raw, t, tau=tau, dup=dup):
            r = [(b.rng.expovariate(1 / tau) if tau and b.rng.random() < 0.5 else 0.0, raw)]
            return r + [(b.rng.expovariate(1 / tau), raw)] if dup and b.rng.random() < dup else r

        for _ in range(a.n):
            command = b.rng.choice(("enable", "stop", "release", "fan", "origin", "reboot"))
            pre, fn, pred = COMMANDS[command]
            if b.to(pre) is None:
                rows.append({"verdict": "NOT READY"})
                continue
            b.look()
            t0, b.si.up_rule = time.monotonic(), up
            time.sleep(0.05)
            said, words = ask(b, fn)
            time.sleep(0.35)
            seen, state = b.looked(), b.si.state
            calm(b)
            sent = next((m for t, m, ok in list(b.si.down) if t >= t0 and pred(m)), None)
            done = sent is not None and any(m.seq == sent.seq and (m.ok if isinstance(m, wire.Reply) else True) for t, m in list(b.si.up) if t >= t0 and isinstance(m, ANSWERS))
            after = [m.status.state for t, m in list(b.si.up) if command == "stop" and t > time.monotonic() - 0.2 and isinstance(m, wire.StatusMsg)]
            moved_after += any(s in DRIVEN for s in after)
            back = b.until(lambda: b.m.lost is None, 8.0)
            r = {"case": "shuffle", "tau_ms": tau * 1e3, "command": command, "said": said, "words": words[:80], "done": done, "verdict": verdict(said, done) if sent or said != "ok" else "said ok, nothing sent", "back": back, "state": state, **seen}
            rows.append(r)
            print(json.dumps(r), flush=True)
        print(f"# shuffle tau {tau * 1e3} ms: n={len(rows)} {dict(Counter(r['verdict'] for r in rows))}; shown older {sum(r.get('back', 0) is not True and r.get('back_ms', 0) > 0 for r in rows)} (max {max((r.get('back_ms', 0) for r in rows), default=0)} ms); driven after a Stop {moved_after}")


def old_frame(b: Bench, a) -> None:
    """One old frame put into a running connection: a STATUS from another state, a HEALTH with the other supply."""
    b.to("off")
    kept = {"off": b.si.raw_status}
    b.to("on")
    kept["on"] = b.si.raw_status
    b.to("stopped")
    kept["stopped"] = b.si.raw_status
    health = next(m for _, m in reversed(b.si.up) if isinstance(m, wire.HealthMsg))
    kept["health"] = wire.encode(replace(health, mpwr=replace(health.mpwr, on=not health.mpwr.on)))
    for state, what in (("on", "off"), ("on", "stopped"), ("off", "on"), ("stopped", "on"), ("on", "health")):
        rows = []
        for _ in range(a.n):
            if b.to(state) is None:
                continue
            t0, n_ev = time.monotonic(), len(b.m.log.events())
            b.look()
            b.si.later(0.0, lambda: b.si._hand(kept[what]))
            time.sleep(0.6)
            stops = sum(t >= t0 and power("stop")(m) for t, m, ok in list(b.si.down))
            r = {"case": "old_frame", "in": state, "put": what, "stops": stops, "board": b.si.state, "host": b.m.status().state, "lost": [str(e.get("reason") or e.get("why"))[:80] for e in b.m.log.events()[n_ev:] if e["kind"] in ("lost", "rt_link_state")], **b.looked()}
            rows.append(r)
            print(json.dumps(r), flush=True)
            b.until(lambda: b.m.lost is None, 6.0)
        print(f"# old_frame {what} put into {state}: n={len(rows)} board afterwards {dict(Counter(r['board'] for r in rows))}, link lost {sum(bool(r['lost']) for r in rows)}, shown older {sum(r['back'] > 0 for r in rows)}, state wrong ms max {max((r['state_wrong_ms'] for r in rows), default=0)}, supply wrong ms max {max((r['supply_wrong_ms'] for r in rows), default=0)}")


def stop_moving(b: Bench, a) -> None:
    """A Stop in a move while the board's frames are held up or shuffled: how long until the board has it, and does anything move afterwards."""
    for how in ("none", "shuffle", "stall40", "cut", "old_on"):
        rows = []
        for _ in range(a.n):
            if b.to("on") is None:
                continue
            m = b.m
            rest = list(m._snap().pose)
            dt = 1 / 400
            poses = [[*rest[:2], rest[2] + 3.0 * np.sin(2 * np.pi * 0.7 * k * dt) * min(1.0, k * dt / 0.4), *rest[3:]] for k in range(1000)]
            try:
                m.client.load_trajectory(b.rng.randrange(1, 10**6), dt, poses)
                m.client.rpc("start_trajectory")
            except Exception as e:  # noqa: BLE001 the words are the result
                print(json.dumps({"case": "stop_moving", "how": how, "verdict": f"no move: {e}"}))
                continue
            time.sleep(b.rng.uniform(0.6, 1.4))
            on = b.si.raw_status
            q0 = b.si.q.copy()
            time.sleep(0.02)
            moving = float(np.degrees(np.abs(b.si.q - q0)).max()) / 0.02
            if how == "shuffle":
                b.si.up_rule = lambda msg, raw, t: [(b.rng.expovariate(1 / 0.01), raw)]
            elif how == "stall40":
                b.si.frozen = True
                b.si.later(0.04, b.si.thaw)
            elif how == "cut":
                b.si.blocked = True
            t0 = time.monotonic()
            said = ask(b, lambda b: b.m.power("stop"))
            if how == "old_on":  # "on" once more, three times after the Stop
                for d in (0.02, 0.1, 0.3):
                    b.si.later(d, lambda: b.si._hand(on))
            time.sleep(0.45)
            q1 = b.si.q.copy()
            time.sleep(0.5)
            rest_moved = float(np.degrees(np.abs(b.si.q - q1)).max())
            ups = [(t, x.status.state) for t, x in list(b.si.up) if t >= t0 and isinstance(x, wire.StatusMsg)]
            reached = next((t for t, x, ok in list(b.si.down) if t >= t0 and power("stop")(x)), None)
            stopped = next((t for t, s in ups if s == "stopped"), None)
            again = stopped is not None and any(s in DRIVEN for t, s in ups if t > stopped)
            calm(b)
            r = {"case": "stop_moving", "how": how, "said": said, "deg_s_before": round(moving, 2), "stop_at_board_ms": ms(reached - t0) if reached else None, "stopped_ms": ms(stopped - t0) if stopped else None, "driven_again": again, "moved_after_deg": round(rest_moved, 4),
                 "verdict": "stopped, still" if stopped and not again and rest_moved < 0.05 else "NOT STOPPED OR MOVED"}
            rows.append(r)
            print(json.dumps(r), flush=True)
            b.until(lambda: b.m.lost is None, 6.0)
        x = [r["stopped_ms"] for r in rows if r["stopped_ms"] is not None]
        print(f"# stop_moving {how}: n={len(rows)} {dict(Counter(r['verdict'] for r in rows))}; stopped after ms median {st.median(x) if x else None} max {max(x, default=None)}; moving before deg/s median {st.median([r['deg_s_before'] for r in rows]) if rows else None}")


CASES = {f.__name__: f for f in (matrix, kill_at_enable, stale_on, owed_stop, origin_cut, zero_write, diag_eats, low_seqs, supply_race, shuffle, old_frame, stop_moving)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=list(CASES)), ap.add_argument("--n", type=int, default=3), ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--only"), ap.add_argument("--disorder")
    a = ap.parse_args()
    t0 = time.monotonic()
    if a.case == "zero_write":  # (its machines are its own)
        b = Bench.__new__(Bench)
        b.binary, b.rng, b.m, b.watch = daemon_binary(), random.Random(a.seed), None, None
        zero_write(b, a)
        return
    b = Bench(a.seed)
    try:
        b.open()
        print(f"# {a.case} n={a.n} seed={a.seed}: open, board {b.si.state}, off after {b.to('off')} s", flush=True)
        CASES[a.case](b, a)
    finally:
        b.close()
        print(f"# {a.case}: {time.monotonic() - t0:.0f} s, frames up {len(b.si.up)}, down {len(b.si.down)}", flush=True)


if __name__ == "__main__":
    main()
