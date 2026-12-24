"""A/B of two checkouts of this repo in the FULL simulator: the hub (host.server) with its emulator, its Rust daemon and the emulated camera.

    python3 sim_ab.py run --a DIR --b DIR --pairs N --out OUT [--k K] [--steps S] [--secs S] [--burn N] [--together] [--tag T] [--first-pair I] [--port P] [--tap]
    cd DIR_A && SP2_STATE_DIR=/tmp/none .venv/bin/python /path/to/sim_ab.py read OUT      -> OUT/trials.json: every trial's tape and link log read back
    python3 sim_ab.py table OUT... [--bad]                                                -> counts, medians, paired tests; --bad: a line a bad trial
    cd DIR_A && SP2_STATE_DIR=/tmp/none .venv/bin/python /path/to/sim_ab.py late OUT...   -> how late the plate answered new targets, and how restless it was

One trial = a fresh hub of that version (own state folder, own port, 127.0.0.1), then by the command-line client of the SAME version:
`power motor on`, `power enable`, `sim place xy=40,20`, `mode balance --secs 30 --at 0,0 --steps 5 --record NAME`, `power release`.
A fresh hub a trial, so both versions start from the same state and the same emulator seed (the hub always launches it with seed 0).
Trials go in turn, A B B A ..., one hub at a time; `--together`: the two of a pair at the same time (only where both were shown to keep pace).
`--steps` draws nothing at random: host/client/trials.py disturbance(n) is a fixed golden-angle sequence, so both versions get the same targets
(checked against the tapes). But the client times it on the WALL (S s, then 0.7 s for a refusal), while the trial's 30 s are link time: on an
emulator that runs at k of real time a target comes every (S + 0.7)*k link s. `--k` asks the hub for a rate the emulator can hold (`sim timescale`),
and --steps S = 5.7/k - 0.7 then gives the ball its targets where a machine that keeps real time would (every 5.7 s of its own time).
`--burn N`: N processes that only burn CPU, at normal priority, from just before the trial to its end.
`--tap`: also writes, per hub process, whether it loaded vision.sensor / vision.camd and how often it asked VisionSensor for its prior (OUT/tap.PID).

During a trial a thread reads the emulator's shared clock file (host/base/clock.py: 12 float64) without its lock, 50 times a second: how far the
world is behind the link's line, `world_behind` (wall s since it was last caught up), and the link rate the hub asks for. A torn read is dropped."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import signal
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

TICK = os.sysconf("SC_CLK_TCK")
START = (40.0, 20.0)
SECS, STEP_S = 30.0, 5.0
TAP = r'''"""PYTHONPATH tap (one probe run only): does any process of a hub load vision.sensor / vision.camd / the QoS hook, build a VisionSensor or ask its `_prior`?"""
import json, os, sys, threading, time

OUT = os.environ.get("SIM_AB_TAP")


def _run():
    counts = {"init": 0, "prior": 0}
    done, last = set(), None
    while True:
        m = sys.modules.get("vision.sensor")
        if m is not None and hasattr(m, "VisionSensor") and "s" not in done:
            done.add("s")
            V = m.VisionSensor
            i0, p0 = V.__init__, V._prior

            def init(self, *a, **k):
                counts["init"] += 1
                return i0(self, *a, **k)

            def prior(self, *a, **k):
                counts["prior"] += 1
                return p0(self, *a, **k)

            V.__init__, V._prior = init, prior
        now = {"argv": " ".join(sys.orig_argv)[:120], "vision.sensor": m is not None, "vision.camd": "vision.camd" in sys.modules,
               "threadqos": [n for n in sys.modules if n.endswith("threadqos")], **counts}
        if now != last:
            last = dict(now)
            try:
                with open(f"{OUT}.{os.getpid()}", "w") as f:
                    f.write(json.dumps(now) + "\n")
            except OSError:
                pass
        time.sleep(0.05)


if OUT:
    threading.Thread(target=_run, daemon=True).start()
'''


def steal() -> float:
    """CPU s the hypervisor gave to others while a core here wanted to run, since boot."""
    return int(Path("/proc/stat").read_text().splitlines()[0].split()[8]) / TICK


def cpu_total() -> tuple[float, float]:
    """(busy s, all s) of every core since boot."""
    v = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    idle = v[3] + v[4]
    return (sum(v) - idle) / TICK, sum(v) / TICK


def tree(root: int) -> dict[int, tuple[str, float]]:
    """pid -> (command line, cpu s) of `root` and everything below it."""
    par, info = {}, {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            st = (d / "stat").read_text()
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        f = st[st.rindex(")") + 2 :].split()
        par[int(d.name)] = int(f[1])
        info[int(d.name)] = (cmd, (int(f[11]) + int(f[12])) / TICK)
    out = {}
    for pid in info:
        p = pid
        while p and p != root:
            p = par.get(p, 0)
        if p == root:
            out[pid] = info[pid]
    return out


def role(cmd: str) -> str:
    for key, name in (("host.emu.emulator", "emulator"), ("sp2-daemon", "daemon"), ("host.server", "hub")):
        if key in cmd:
            return name
    return "other"


class ClockWatch(threading.Thread):
    def __init__(self, path: str):
        super().__init__(daemon=True)
        self.fd, self.rows, self.go = os.open(path, os.O_RDONLY), [], True

    def look(self):
        a, b = os.pread(self.fd, 96, 0), os.pread(self.fd, 96, 0)
        if a[:64] != b[:64]:
            return None
        v = struct.unpack("12d", a)
        m = time.monotonic()
        lin = v[1] + (m - v[2]) * v[3]
        # wall, link rate asked, line, world, wall s since the world advanced, world_behind, capacity
        return (m, v[3], lin, v[5], m - v[6], m - v[7], v[9])

    def run(self):
        while self.go:
            if (r := self.look()) is not None:
                self.rows.append(r)
            time.sleep(0.02)

    def report(self) -> dict:
        self.go = False
        self.join()
        os.close(self.fd)
        r = self.rows
        if len(r) < 10:
            return {"samples": len(r)}
        lag = sorted(x[2] - x[3] for x in r)
        q = lambda xs, p: xs[min(len(xs) - 1, int(p * len(xs)))]  # noqa: E731
        behind = sorted(x[5] for x in r)
        # the slowest 1 s of the trial: world s per wall s
        slow, j = 9.0, 0
        for i in range(len(r)):
            while r[i][0] - r[j][0] > 1.0:
                j += 1
            if r[i][0] - r[j][0] > 0.9:
                slow = min(slow, (r[i][3] - r[j][3]) / (r[i][0] - r[j][0]))
        return {
            "samples": len(r),
            "rt": round((r[-1][3] - r[0][3]) / (r[-1][0] - r[0][0]), 4),
            "rt_worst_1s": round(slow, 3),
            "rate_min": round(min(x[1] for x in r), 3),
            "rate_end": round(r[-1][1], 3),
            "world_behind_max_s": round(behind[-1], 3),
            "world_behind_p99_s": round(q(behind, 0.99), 3),
            "world_behind_share": round(sum(b > 0.02 for b in behind) / len(behind), 4),
            "lag_ms": {"p50": round(q(lag, 0.5) * 1e3, 2), "p99": round(q(lag, 0.99) * 1e3, 2), "max": round(lag[-1] * 1e3, 2)},
            "stall_max_s": round(max(x[4] for x in r), 3),
            "capacity_min": round(min(x[6] for x in r), 3),
            "bins": self.bins(r),
        }

    @staticmethod
    def bins(r: list) -> list:
        """Per half link second: [link t at its end, lowest rate asked, world s per wall s, most the world was behind (wall s), its capacity]. The link t is
        the one of the hub's log and tape, so the trial's own 30 s can be cut out of the command's (way home before, export of the recording after)."""
        out, first = [], 0
        for i in range(1, len(r)):
            if r[i][2] - r[first][2] >= 0.5 or i == len(r) - 1:
                part = r[first : i + 1]
                rt = (part[-1][3] - part[0][3]) / max(part[-1][0] - part[0][0], 1e-9)
                out.append([round(part[-1][2], 2), round(min(x[1] for x in part), 3), round(rt, 3), round(max(x[5] for x in part), 3), round(min(x[6] for x in part), 3)])
                first = i
        return out


class Hub:
    def __init__(self, ver: str, root: Path, port: int, state: Path, tap: dict | None = None):
        self.ver, self.root, self.port, self.state = ver, root, port, state
        (state / "links").mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "SP2_STATE_DIR": str(state),
            "SP2_NO_JOBDESK": "cloud session: no jobdesk",
            "SP2_WHO": "sim-ab",
            **(tap or {}),
        }
        self.env.pop("SP2_DAEMON_BIN", None)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        self.err = open(state / f"hub-{stamp}.err", "wb")
        self.link_log = state / "links" / f"link-{stamp}.jsonl"
        self.proc = subprocess.Popen(
            [str(root / ".venv/bin/python"), "-m", "host.server", str(port), "127.0.0.1", "--machine", "emu", "--camera", "emu",
             "--stage-max", "S2", "--log", str(self.link_log)],
            cwd=root, env=self.env, stdout=self.err, stderr=self.err, start_new_session=True,
        )  # fmt: skip

    def cli(self, *a: str, timeout: float = 900.0) -> tuple[int, dict]:
        p = subprocess.run(
            [str(self.root / ".venv/bin/python"), "-m", "host.client", "--hub", f"emu:{self.port}", *a],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=timeout,
        )  # fmt: skip
        try:
            return p.returncode, json.loads(p.stdout)
        except ValueError:
            return p.returncode, {"stdout": p.stdout[-2000:], "stderr": p.stderr[-2000:]}

    def wait_up(self, timeout: float = 120.0) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise RuntimeError(f"hub {self.ver} died: {self.proc.returncode}, see {self.err.name}")
            try:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{self.port}/api/robot", timeout=2).read()
                kinds = {role(c) for c, _ in tree(self.proc.pid).values()}
                if {"emulator", "daemon"} <= kinds:
                    return
            except OSError:
                pass
            time.sleep(0.25)
        raise RuntimeError("hub not up")

    def facts(self) -> dict:
        """What this hub really runs: its daemon's bytes (from the running process), its checkout, the emulator's clock file."""
        out: dict = {}
        for pid, (cmd, _) in tree(self.proc.pid).items():
            if role(cmd) == "daemon":
                out["daemon_exe"] = os.readlink(f"/proc/{pid}/exe")
                out["daemon_sha256"] = hashlib.sha256(Path(f"/proc/{pid}/exe").read_bytes()).hexdigest()
            elif role(cmd) == "emulator":
                args = cmd.split()
                out["clock"] = args[args.index("--clock") + 1]
                out["emulator_seed"] = args[args.index("--seed") + 1]
        out["sha"] = subprocess.run(["git", "-C", str(self.root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        return out

    def stop(self) -> None:
        self.proc.send_signal(signal.SIGTERM)
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()
        self.err.close()


def trial(ver: str, root: Path, port: int, out: Path, name: str, delay: float, a: argparse.Namespace, burners: list) -> dict:
    row: dict = {"name": name, "ver": ver, "wall": time.strftime("%H:%M:%S", time.gmtime())}
    b0, a0 = cpu_total()
    time.sleep(0.5)
    b1, a1 = cpu_total()
    row["machine"] = {"nproc": os.cpu_count(), "busy_cores_before": round((b1 - b0) / (a1 - a0) * os.cpu_count(), 2)}
    hub = Hub(ver, root, port, out / "state" / ver, {"PYTHONPATH": str(out / "tapped"), "SIM_AB_TAP": str(out / f"tap.{ver}")} if a.tap else None)
    try:
        row["link_log"] = hub.link_log.name
        hub.wait_up()
        row["facts"] = hub.facts()
        steps = []
        for cmd in (("power", "motor", "on"), ("power", "enable")):
            for attempt in range(8):  # (an Enable right after a fresh boot is refused "the platform is moving" now and then)
                rc, doc = hub.cli(*cmd)
                steps.append([" ".join(cmd), rc, attempt, (doc.get("error") or {}).get("message", "")[:160]])
                if rc == 0:
                    break
                time.sleep(1.0)
        row["setup"] = steps
        if a.k is not None:
            rc, doc = hub.cli("sim", "timescale", "--k", f"{a.k:g}")
            row["setup"].append(["sim timescale", rc, 0, (doc.get("error") or {}).get("message", "")[:160]])
        rc, doc = hub.cli("sim", "place", f"xy={START[0]:g},{START[1]:g}")
        row["setup"].append(["sim place", rc, 0, (doc.get("error") or {}).get("message", "")[:160]])
        time.sleep(delay)  # (the camera's noise is a fixed stream from the seed: each pair starts it elsewhere, both versions alike)
        if burners:
            for b in burners:
                b.send_signal(signal.SIGCONT)
            time.sleep(3.0)
        cpu0, watch = {p: c for p, c in tree(hub.proc.pid).items()}, ClockWatch(row["facts"]["clock"])
        b0, a0 = cpu_total()
        t0, st0 = time.monotonic(), steal()
        watch.start()
        rc, doc = hub.cli("mode", "balance", "--secs", f"{a.secs:g}", "--at", "0,0", "--steps", f"{a.steps:g}", "--record", name, "--full")
        row["emu"] = watch.report()
        for b in burners:
            b.send_signal(signal.SIGSTOP)
        b1, a1 = cpu_total()
        row["machine"]["steal_cores"] = round((steal() - st0) / (time.monotonic() - t0), 3)
        row["mode_rc"], row["trial_wall_s"] = rc, round(time.monotonic() - t0, 1)
        row["result"] = doc
        cpu = {}
        for p, (cmd, c) in tree(hub.proc.pid).items():
            cpu[role(cmd)] = cpu.get(role(cmd), 0.0) + c - (cpu0[p][1] if p in cpu0 else 0.0)
        row["cpu_cores"] = {k: round(v / row["trial_wall_s"], 2) for k, v in cpu.items()}
        row["machine"].update(busy_cores=round((b1 - b0) / (a1 - a0) * os.cpu_count(), 2), load1=round(os.getloadavg()[0], 2))
        rc, doc = hub.cli("frame")
        row["after"] = {k: (doc.get("sim") or {}).get(k) for k in ("ball", "gone")}
        rc, doc = hub.cli("power", "release")
        row["setup"].append(["power release", rc, 0, (doc.get("error") or {}).get("message", "")[:160]])
    except Exception as e:  # noqa: BLE001 a trial that could not run is a row that says so
        row["error"] = f"{type(e).__name__}: {e}"
    finally:
        hub.stop()
    return row


def run(a: argparse.Namespace) -> None:
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    vers = {"A": Path(a.a).resolve(), "B": Path(a.b).resolve()}
    if a.tap:
        (out / "tapped").mkdir(exist_ok=True)
        (out / "tapped" / "sitecustomize.py").write_text(TAP)
    burners = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(a.burn)]
    for b in burners:
        b.send_signal(signal.SIGSTOP)
    try:
        for i in range(a.first_pair, a.first_pair + a.pairs):
            order = "AB" if i % 2 == 0 else "BA"
            one = lambda ver: trial(ver, vers[ver], a.port + "AB".index(ver), out, f"{a.tag}-{i:03d}-{ver}", 0.13 * (i % 23), a, burners)  # noqa: B023, E731
            if a.together:
                with ThreadPoolExecutor(2) as ex:
                    rows = list(ex.map(one, order))
            else:
                rows = map(one, order)
            for row in rows:
                row.update(pair=i, burn=a.burn, k=a.k, steps=a.steps, secs=a.secs, together=a.together)
                with open(out / "raw.jsonl", "a") as f:
                    f.write(json.dumps(row) + "\n")
                r = (row.get("result") or {}).get("result") or (row.get("result") or {}).get("error", {}).get("result") or {}
                s, e = r.get("score") or {}, row.get("emu") or {}
                print(row["wall"], row["name"], row.get("error") or "", "rc", row.get("mode_rc"), "held", s.get("held_s"), "final", s.get("final_mm"), "| rt", e.get("rt"),
                      "behind", e.get("world_behind_max_s"), e.get("world_behind_share"), "rate", e.get("rate_min"), "cap", e.get("capacity_min"), "|", row.get("cpu_cores"),
                      row["machine"], row.get("trial_wall_s"), "s", flush=True)  # fmt: skip
    finally:
        for b in burners:
            b.kill()  # (a stopped one too)


# ---- read: the tapes and link logs, with the repo's own readers

TOL, REACH, NEAR = 20.0, 10.0, 20.0  # mm: S2_BALL_MM; step_score's own tolerance; "final" of a good trial
GAP = 1.5 / 120  # s: two frames further apart than this have one missing between them


def link_faults(path: Path, t0: float, t1: float) -> dict:
    """What the hub's own link log says from the hub's first `on` to the trial's end (link s, t: from the trial's start): faults, stalls, lost links."""
    ev = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            ev.append(json.loads(line))
        except ValueError:
            pass
    bad = [e for e in ev if e.get("t", 1e9) <= t1 + 0.3 and (str(e.get("kind", "")).endswith(("_stall", "_hold")) or e.get("kind") in ("lost", "trip", "rt_link_state", "reconnect_failed", "motion_abandoned", "fault_text", "fault_snapshot")
           or (e.get("kind") == "state" and e.get("state") in ("fault", "stopped")))]  # fmt: skip
    kinds: dict = {}
    for e in bad:
        if e["t"] >= t0 - 1.0 and not (e["kind"] == "rt_link_state" and e.get("up")):
            k = e["kind"] + (":" + str(e.get("state")) if e["kind"] == "state" else "")
            kinds[k] = kinds.get(k, 0) + 1
    return {"log": path.name, "kinds": kinds, "events": [{**{k: v for k, v in e.items() if k not in ("health_tail", "health_trend", "link", "picture")}, "t": round(e["t"] - t0, 3)} for e in bad][:12]}


def one(row: dict, out: str) -> dict:
    import numpy as np
    from bench import inputs
    from bench.ballrun import read_ball
    from host.base import tracking
    from hw.ball import BALLS, BENCH

    res = (row.get("result") or {}).get("result") or {}
    trial, score = res.get("trial") or {}, res.get("score") or {}
    r = {k: row.get(k) for k in ("name", "pair", "ver", "burn", "error", "mode_rc", "trial_wall_s", "emu", "machine", "cpu_cores")}
    r["daemon"] = (row.get("facts") or {}).get("daemon_sha256", "")[:12]
    r["ended"] = trial.get("ended")
    r["checks_failed"] = [c["name"].split(":")[0] for c in trial.get("checks", []) if not c["ok"]]
    r["overrun_pct"] = next((c["value"] for c in trial.get("checks", []) if c["name"] == "overrun"), None)
    r["cli_error"] = ((row.get("result") or {}).get("error") or {}).get("message", "")[:200]
    r["held_s"], r["final_mm"], r["ball_max_mm"] = score.get("held_s"), score.get("final_mm"), (score.get("ball_mm") or {}).get("max")
    r["unseen_s"], r["last_seen_s"] = score.get("unseen_s"), score.get("last_seen_s")
    r["gone"] = (row.get("after") or {}).get("gone")
    state = Path(out) / "state" / row["ver"]
    tapes = sorted((state / "tapes").glob(f"{row['name']}.tape.*"))
    if not tapes:
        r["tape"] = None
        return r
    file, rig, cam = inputs.of(str(tapes[0]))
    b = read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), BALLS[BENCH].radius * 1000)
    ok = np.isfinite(b.xy[:, 0])
    t0 = float(b.t[0])
    r["targets"] = [(round(x, 1), round(y, 1)) for _, x, y in b.marks]
    r["target_at"] = [round(t - t0, 2) for t, _, _ in b.marks]
    goals = np.array([(0.0, 0.0), *((x, y) for _, x, y in b.marks)])[np.searchsorted([m[0] for m in b.marks], b.t, side="right")]
    d = np.hypot(*(b.xy - goals).T)
    dt = np.diff(b.t, append=b.t[-1])
    r["within20_s"] = round(float(dt[ok & (d <= TOL)].sum()), 2)
    r["last_mm"] = round(float(np.median(d[ok][-60:])), 1) if ok.any() else None
    r["r_max_mm"] = round(float(np.nanmax(np.hypot(*b.xy[ok].T))), 1) if ok.any() else None
    r["rail"] = tracking.rail_score(b.t[ok], b.xy[ok]) if ok.sum() > 2 else None
    # the camera: frames that came without the ball, frames that never came, and how late the latest came
    late = b.run.frame_t[b.keep] - b.t
    gaps = np.diff(b.t)
    tick = np.diff(b.run.tick_t)
    r["frames"] = {
        "n": len(b.t),
        "no_ball": int((~ok).sum()),
        "missing": int(np.round(gaps[gaps > GAP] * 120 - 1).sum()),
        "gap_max_ms": round(float(gaps.max()) * 1e3, 1),
        "late_ms": [round(float(np.percentile(late, p)) * 1e3, 2) for p in (50, 99, 100)],
    }
    r["ticks"] = {"n": len(tick) + 1, "gap_p99_ms": round(float(np.percentile(tick, 99)) * 1e3, 2), "gap_max_ms": round(float(tick.max()) * 1e3, 1)}
    r["secs"] = round(float(b.t[-1] - t0), 2)
    logs = [state / "links" / row["link_log"]] if row.get("link_log") else sorted((state / "links").glob("link-*.jsonl"))[:1]
    r["link"] = link_faults(logs[0], t0, float(b.t[-1]))
    # where the ball went over the rail (120 mm) for good, against the end of the timed trial, and how long before that end the last target was sent
    secs = float(row.get("secs") or 30.0)
    end = float(b.run.tick_t[0]) + secs
    sent = [m for m in b.marks if m[0] - t0 > 0.1 and m[0] <= end + 0.05]  # (one sent as the trial ends reaches a hub that balances no more)
    r["lead_s"] = round(max(end - sent[-1][0], 0.0), 2) if sent else None
    far = np.hypot(*b.xy.T) > 120.0
    r["over_at_s"] = round(float(b.t[np.flatnonzero(far)[0]] - end), 2) if far.any() else None
    mid = ok & (b.t <= end)
    # each target while it stood inside the trial: how long it stood, how far the ball was when it came, when the ball was first within 10 mm of it
    marks = [(t0, 0.0, 0.0), *(m for m in sent if m[0] < end)]
    r["steps"] = []
    for i, (when, x, y) in enumerate(marks):
        until = min(marks[i + 1][0] if i + 1 < len(marks) else end, end)
        seg = mid & (b.t >= when) & (b.t < until)
        away = np.hypot(b.xy[seg, 0] - x, b.xy[seg, 1] - y)
        hit = np.flatnonzero(away <= REACH)
        way = np.array([x, y]) - b.xy[seg][0] if len(away) else np.zeros(2)  # (from the ball to the target when it came)
        past = (b.xy[seg] - (x, y)) @ way / max(float(np.hypot(*way)), 1e-9) if len(away) else np.zeros(1)
        r["steps"].append({"stood_s": round(until - when, 2), "from_mm": round(float(away[0]), 1) if len(away) else None,
                           "reach_s": round(float(b.t[seg][hit[0]] - when), 3) if len(hit) else None, "past_mm": round(max(float(past.max()), 0.0), 1)})  # fmt: skip
    r["frames"].update(no_ball_in_trial=int((~ok & (b.t <= end)).sum()), missing_in_trial=int(np.round(gaps[(gaps > GAP) & (b.t[1:] <= end)] * 120 - 1).sum()))
    r["at_end_mm"] = round(float(d[mid][-1]), 1)
    r["r_max_in_trial_mm"] = round(float(np.hypot(*b.xy[mid].T).max()), 1)
    r["within20_in_trial_s"] = round(float(dt[mid & (d <= TOL)].sum()), 2)
    lost = r["gone"] is not None or r["ended"] not in ("done",) or r["final_mm"] is None
    r["lost"] = bool(r["gone"] is not None or (r["r_max_mm"] or 0) > 140)
    r["bad"] = bool(lost or (r["rail"] or {}).get("contacts") or (r["final_mm"] or math.inf) > NEAR)
    e = r["emu"] or {}
    k = row.get("k") or 1.0
    if cut := [x for x in e.pop("bins", []) if t0 + 0.5 <= x[0] <= end + 0.5]:  # the trial's own 30 s only
        e = r["emu"] = {**e, "whole_command": {x: e[x] for x in ("rt", "rate_min", "world_behind_max_s", "capacity_min")},
                        "rt": round(float(np.median([x[2] for x in cut])), 4), "rate_min": min(x[1] for x in cut),
                        "world_behind_max_s": max(x[3] for x in cut), "capacity_min": min(x[4] for x in cut)}  # fmt: skip
        r["rate_cut_share"] = round(sum(x[1] < 0.999 * k for x in cut) / len(cut), 3)
    r["k"], r["asked_steps_s"], r["tag"] = k, row.get("steps"), row["name"].split("-")[0]
    # behind: the hub had to lower the link rate below the one asked, or the world stood a tenth of a second behind the link, or it ran under 99 % of the rate asked
    r["emu_behind"] = bool(e.get("rate_min", k) < k * 0.999 or e.get("world_behind_max_s", 0) > 0.1 or e.get("rt", k) < 0.99 * k)
    return r


def read(a: argparse.Namespace) -> None:
    sys.path.insert(0, os.getcwd())
    out = Path(a.out).resolve()
    rows = [json.loads(x) for x in (out / "raw.jsonl").read_text().splitlines()]
    with ProcessPoolExecutor(a.jobs) as ex:
        got = list(ex.map(one, rows, [str(out)] * len(rows)))
    (out / "trials.json").write_text(json.dumps(got, indent=1))
    print(f"{len(got)} trials -> {out / 'trials.json'}")


# ---- late: how late the commanded tilt answers a new target, trial by trial, against the median trial

def answer(row: dict, out: str):
    """The commanded tilt toward each new target (per mm of its distance), -0.35 to +0.45 s about it, the median over the trial's targets; and how much the
    commanded tilt still moves in the last 0.25 s before the next target (deg, the median over the targets)."""
    import numpy as np
    from bench import inputs
    from bench.ballrun import read_ball
    from hw.ball import BALLS, BENCH

    grid = np.arange(-0.35, 0.45, 0.002)
    tape = sorted((Path(out) / "state" / row["ver"] / "tapes").glob(f"{row['name']}.tape.*"))[0]
    file, rig, cam = inputs.of(str(tape))
    b = read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), BALLS[BENCH].radius * 1000)
    t, sp = b.run.tick_t, b.run.setpoint
    tilt, seen, rest = np.c_[sp[:, 4], -sp[:, 3]], [], []
    for i, (when, x, y) in enumerate(b.marks):
        if when - t[0] > 1.0 and (j := np.searchsorted(t, [when - 0.25, when]))[1] - j[0] > 50:
            rest.append(float(np.hypot(*sp[j[0] : j[1], 3:5].std(0))))
        way = np.array([x, y]) - b.xy[max(int(np.searchsorted(b.t, when)) - 3, 0)]
        far = float(np.hypot(*way))
        if i and t[0] + 0.35 <= when <= min(t[-1] - 0.45, t[0] + float(row.get("secs") or 30.0) - 0.6) and far > 30:
            a = np.interp(when + grid, t, tilt @ (way / far))
            seen.append((a - a[:40].mean()) / far)
    return row["name"], np.median(seen, 0) if seen else None, float(np.median(rest)) if rest else math.nan


def late(a: argparse.Namespace) -> None:
    import numpy as np

    sys.path.insert(0, os.getcwd())
    jobs = [(r, str(Path(o).resolve())) for o in a.out for r in map(json.loads, (Path(o) / "raw.jsonl").read_text().splitlines()) if not r.get("error")]
    with ProcessPoolExecutor(a.jobs) as ex:
        got = [g for g in ex.map(answer, *zip(*jobs, strict=True)) if g[1] is not None]
    ref, rows = np.median([g[1] for g in got], 0), []
    pace = {r["name"]: r["emu"]["rt"] for r, _ in jobs}
    for name, p, rest in got:
        miss = [float(((p[130 + s : 270 + s] - ref[130:270]) ** 2).mean()) for s in range(-120, 121)]  # (-90 to +190 ms about the target)
        rows.append((2 * (int(np.argmin(miss)) - 120), rest, pace[name], name))
    for ms, rest, rt, name in sorted(rows, reverse=True):
        print(f"{name:14s} answers {ms:+4d} ms against the median trial, commanded tilt before the next target {rest:.2f} deg, pace {rt}")


# ---- table: the paired comparison

def med(x):
    x = sorted(v for v in x if v is not None)
    return None if not x else (x[len(x) // 2] if len(x) % 2 else (x[len(x) // 2 - 1] + x[len(x) // 2]) / 2)


def binom2(k, n):
    if n == 0:
        return 1.0
    k = min(k, n - k)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2**n)


def wilcoxon(d):
    d = [x for x in d if x]
    n = len(d)
    if n < 6:
        return None
    order = sorted(range(n), key=lambda i: abs(d[i]))
    rank, i = [0.0] * n, 0
    while i < n:
        j = i
        while j + 1 < n and abs(d[order[j + 1]]) == abs(d[order[i]]):
            j += 1
        for k in range(i, j + 1):
            rank[order[k]] = (i + j) / 2 + 1
        i = j + 1
    w = sum(r for r, x in zip(rank, d, strict=True) if x > 0)
    mu, sd = n * (n + 1) / 4, math.sqrt(n * (n + 1) * (2 * n + 1) / 24)
    return math.erfc(abs(w - mu) / sd / math.sqrt(2))


def boot(d, n=4000):
    """95 % bootstrap interval of the median pair difference (fixed seed)."""
    import random

    rng, d = random.Random(1), list(d)
    m = sorted(med([rng.choice(d) for _ in d]) for _ in range(n))
    return m[int(0.025 * n)], m[int(0.975 * n)]


def stood(r):
    """The targets the ball had time to get to (a 130 mm step takes about 1.1 s on an emulator that keeps pace)."""
    return [s for s in r.get("steps") or [] if s["stood_s"] >= 1.5]


YES = {
    "bad (lost, rail, or final > 20 mm)": lambda r: r["bad"],
    "ball past 120 mm while balancing": lambda r: r["r_max_in_trial_mm"] >= 120,
    "ball past 120 mm after the trial's end": lambda r: bool((r.get("rail") or {}).get("contacts")) and r["r_max_in_trial_mm"] < 120,
    "ball lost (left the plate, at any time)": lambda r: r["lost"],
    "link fault or lost link in the trial": lambda r: bool({k for k in (r.get("link") or {}).get("kinds", {}) if k in ("lost", "trip", "state:fault")}),
    "emulator fell behind": lambda r: r["emu_behind"],
    "hub's own verdict not ok": lambda r: bool(r["checks_failed"]) or r["ended"] != "done",
}
NUM = {
    "held_s (longest stretch within 20 mm)": lambda r: r["held_s"],
    "within20_s (all time within 20 mm of the target)": lambda r: r.get("within20_s"),
    "final_mm": lambda r: r["final_mm"],
    "farthest from the centre while balancing, mm": lambda r: r.get("r_max_in_trial_mm"),
    "reach_s (first within 10 mm), median of the targets": lambda r: med([s["reach_s"] for s in stood(r)]),
    "largest overshoot past a target, mm": lambda r: max((s["past_mm"] for s in stood(r)), default=None),
    "targets that stood 1.5 s or more": lambda r: len(stood(r)),
    "of those never reached": lambda r: sum(s["reach_s"] is None for s in stood(r)),
    "last target sent, s before the end": lambda r: r.get("lead_s"),
    "camera frames without the ball, in the trial": lambda r: (r.get("frames") or {}).get("no_ball_in_trial"),
    "camera frames missing, in the trial": lambda r: (r.get("frames") or {}).get("missing_in_trial"),
    "longest gap between frames, ms": lambda r: (r.get("frames") or {}).get("gap_max_ms"),
    "late host ticks, %": lambda r: r.get("overrun_pct"),
    "emulator real-time factor": lambda r: (r.get("emu") or {}).get("rt"),
    "world_behind max, s": lambda r: (r.get("emu") or {}).get("world_behind_max_s"),
}


def table(a: argparse.Namespace) -> None:
    for out in a.out:
        rows = [r for r in json.loads((Path(out) / "trials.json").read_text())]
        for burn in sorted({r["burn"] for r in rows}):
            by = {}
            for r in rows:
                if r["burn"] == burn:
                    by.setdefault(r["pair"], {})[r["ver"]] = r
            err = [(i, v, p[v]["error"] or "no tape") for i, p in by.items() for v in p if p[v].get("error") or p[v].get("tape", 1) is None]
            pairs = [p for i, p in sorted(by.items()) if len(p) == 2 and not any(p[v].get("error") or p[v].get("tape", 1) is None for v in p)]
            print(f"\n== {out} burn={burn}: {len(pairs)} whole pairs; not run: {err}")
            for name, f in YES.items():
                xa, xb = [bool(f(p["A"])) for p in pairs], [bool(f(p["B"])) for p in pairs]
                x, y = sum(i and not j for i, j in zip(xa, xb, strict=True)), sum(j and not i for i, j in zip(xa, xb, strict=True))
                print(f"{name:52s} A {sum(xa):3d}/{len(xa)}  B {sum(xb):3d}/{len(xb)}   only A {x}, only B {y}, McNemar p={binom2(x, x + y):.3f}")
            for name, f in NUM.items():
                v = [(f(p["A"]), f(p["B"])) for p in pairs]
                d = [y - x for x, y in v if x is not None and y is not None]
                if not d:
                    continue
                up, dn, w, ci = sum(x > 0 for x in d), sum(x < 0 for x in d), wilcoxon(d), boot(d)
                print(f"{name:52s} A {med([x for x, _ in v])!s:>8.8}  B {med([y for _, y in v])!s:>8.8}   B-A median {med(d):+.3f} [{ci[0]:+.3f}, {ci[1]:+.3f}] up {up} down {dn} sign p={binom2(up, up + dn):.3f} wilcoxon p={'-' if w is None else f'{w:.3f}'}")
        for lo, hi in ((0.0, 0.9), (0.9, 99.0)):
            n = {v: [bool(p[v]["bad"]) for p in pairs if p[v]["lead_s"] is not None and lo <= p[v]["lead_s"] < hi] for v in "AB"}
            print(f"last target sent {lo:g} to {hi:g} s before the end: " + ", ".join(f"{v} {sum(n[v])} bad of {len(n[v])}" for v in "AB"))
        for v in "AB":
            every = [s for p in pairs for s in stood(p[v])]
            print(f"{v}: {sum(s['reach_s'] is not None for s in every)} of {len(every)} targets that stood 1.5 s or more were reached, "
                  f"median {med([s['reach_s'] for s in every])} s, slowest {max((s['reach_s'] or 0 for s in every), default=None)} s")  # fmt: skip
        if a.bad:
            for r in sorted((r for r in rows if r.get("bad")), key=lambda r: r["name"]):
                e, f, s = r["emu"], r["frames"], stood(r)
                print(f"{r['name']} lost={r['lost']} held={r['held_s']} final={r['final_mm']} over_120_at={r['over_at_s']} last target {r['lead_s']} s before the end, "
                      f"{r['steps'][-1]['from_mm']} mm away; before it: {sum(x['reach_s'] is not None for x in s)}/{len(s)} targets reached, farthest {r['r_max_in_trial_mm']} mm in the trial | rt {e['rt']} "
                      f"behind {e['world_behind_max_s']} | frames missing {f['missing_in_trial']} no ball {f['no_ball_in_trial']} | late ticks {r['overrun_pct']} % | link {r['link']['kinds']}")  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--a", required=True)
    r.add_argument("--b", required=True)
    r.add_argument("--pairs", type=int, required=True)
    r.add_argument("--first-pair", type=int, default=0)
    r.add_argument("--out", required=True)
    r.add_argument("--tag", default="q")
    r.add_argument("--burn", type=int, default=0)
    r.add_argument("--k", type=float, default=None, help="link s per wall s asked for the trial (default: the hub's, 1)")
    r.add_argument("--steps", type=float, default=STEP_S, help="the client's --steps, wall s")
    r.add_argument("--secs", type=float, default=SECS)
    r.add_argument("--together", action="store_true")
    r.add_argument("--port", type=int, default=8790)
    r.add_argument("--tap", action="store_true")
    r.set_defaults(fn=run)
    r = sub.add_parser("read")
    r.add_argument("out")
    r.add_argument("--jobs", type=int, default=3)
    r.set_defaults(fn=read)
    r = sub.add_parser("late")
    r.add_argument("out", nargs="+")
    r.add_argument("--jobs", type=int, default=3)
    r.set_defaults(fn=late)
    r = sub.add_parser("table")
    r.add_argument("out", nargs="+")
    r.add_argument("--bad", action="store_true")
    r.set_defaults(fn=table)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
