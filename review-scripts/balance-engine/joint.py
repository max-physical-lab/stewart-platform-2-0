"""The host's Balance (law, filter, gate, program player, ending, command-age rule) in closed loop with the daemon's engine and a light ball and plate."""
from __future__ import annotations
import math, struct, subprocess, sys, json, zlib
from collections import deque
from pathlib import Path
from types import SimpleNamespace
import numpy as np
S = Path(__file__).resolve().parent
REPO = Path("/home/user/stewart-platform-2-0")
sys.path[:0] = [str(REPO)]
from control import balltests
from control.balancer import Balancer, ControlSpec
from control.estimator import HISTORY, KFSpec
from control.loopmargin import loop_margin
from core.rig import rig_of
from core.units import G_MM
from host.safety.accel import A_PLAN
from host.served.cmdage import CommandAge
from host.session.ballplay import Play
from host.session.modes import Balance, END_S
from host.session.host import LAG
from hw.camera import Camera, CameraSpec, Frame, camera_fps
from hw.ballsample import resolve
from kin.crank import CrankIK, pose_rotation
from kin.tilt import TiltCone
TAPE = json.loads((REPO / "rtcore/testdata/balance_stream.json").read_text())
HOME = np.array([*TAPE["home"], 0, 0, 0], float); PIVOT = np.array(TAPE["pivot"], float); CAP = float(TAPE["cap_deg"])
V_MAX_DEG = json.loads((S / "vmax.json").read_text())["v"]
DT = 1 / 800
NAMES = ("age", "exits", "short", "unver", "budget_out", "viol", "expiries", "mode", "trips", "read", "stride", "refused")

class Engine:
    def __init__(self, which, start):
        self.p = subprocess.Popen([str(S / f"br_{which}/target/release/engbridge"), str(REPO / "rtcore/testdata/balance_stream.json")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.p.stdin.write(struct.pack("<13d", *HOME[:3], *PIVOT, CAP, *start)); self.p.stdin.flush()
        self.t = 4 * DT
    def step(self, op, pose, dt):
        self.p.stdin.write(struct.pack("<8d", op, *pose, dt)); self.p.stdin.flush()
        b = self.p.stdout.read(24 * 8)
        if len(b) != 192: raise RuntimeError(self.p.stderr.read().decode()[-500:])
        o = np.frombuffer(b); return o[:6].copy(), o[6:12].copy(), dict(zip(NAMES, o[12:].tolist()))
    def close(self):
        self.p.stdin.close(); err = self.p.stderr.read().decode(); self.p.wait(); return err

class Host:
    def __init__(self, center): self.setpoint, self.center, self.ticks = HOME.copy(), center, deque([(-1.0, HOME.copy())])
    def belief(self, t):
        out = self.ticks[0][1]
        for ti, v in self.ticks:
            if ti > t - LAG - 1e-12: break
            out = v
        return pose_rotation(*out[3:]), self.center + out[:3]
    def keep(self, t, pose):
        self.setpoint = pose.copy(); self.ticks.append((t, self.setpoint))
        while len(self.ticks) > 1 and self.ticks[1][0] < t - HISTORY: self.ticks.popleft()

SPACE = {  # (tick k, rng) -> dt of the daemon's ticks
    "grid": lambda k, r: DT,
    "late1": lambda k, r: DT if r.random() > 1 / 300 else r.choice([2.5e-3, 5e-3, 12e-3, 24.9e-3]),
    "late2": None,  # two late in a row
    "any": lambda k, r: float(np.exp(r.uniform(math.log(0.63e-3), math.log(5e-3)))),
}

def law_of(truth_k, ctl=None, lag=0.0054):
    law = Balancer(truth_k, PIVOT, CAP, ControlSpec(**(ctl or {})), lag=lag)
    law.bound(CrankIK(rig_of()), HOME, A_PLAN, V_MAX_DEG); return law

def run(engine="tip", test="F6", seed=0, spacing="grid", host="grid", gap=None, gaps=0, kicks=0.0, stop_at=None, jump=None, scale=1.0,
        ctl=None, truth="tennis", secs=24.0, trials=1, trace=False, late_at=None, kick_at=None):
    rng = np.random.default_rng([zlib.crc32(test.encode()), seed, 7])
    ball = resolve(truth); belief = resolve("tennis")
    rig = rig_of(); cam = Camera(rig); center = np.asarray(rig["platform"]["center"], float)
    lag = 0.0054
    e = Engine(engine, HOME); H = Host(center)
    level = np.radians(rng.uniform(-1.5, 1.5, 2))
    fps = camera_fps(rig); spec = CameraSpec(latency=float(rng.uniform(0.012, 0.025)))
    t = e.t; actual = HOME.copy(); x = rng.uniform(-15, 15, 2); v = np.zeros(2)
    a_g = G_MM / (1 + ball.k); roll = a_g * ball.roll / ball.radius
    out = dict(engine=engine, test=test, seed=seed, spacing=spacing, host=host, gap=gap, kicks=kicks, stop_at=stop_at, jump=jump, truth=truth, ctl=ctl)
    peak = dict(read=0.0, stride=0.0, age=0.0, speed=0.0, over_margin=0.0, off=0.0, rail=0, lead=0.0)
    tr = []; last = {}; aged = None; ended = "done"; stopped_ok = None
    qp = None; age_rule = CommandAge(); q2 = deque(); frames = deque(); nextf = t; next_host = t; k = 0; pend_late = 0
    exits0 = 0; missed = []
    for trial in range(trials):
        law = law_of(belief.k, ctl, lag)
        cone = TiltCone(HOME, PIVOT, CAP)
        mode = Balance(law, belief.k, belief.radius_mm, cam, lag=lag, log=False, base=HOME.copy(), cone=cone)
        began = [None]; prog = None
        if test[0] in "GHF":
            prog = balltests.program(test, seed + 100 * trial)
            mode.play = Play(prog, law, lambda at: began.__setitem__(0, at), lambda a, b: None, lambda at, vv: None)
        t0 = t; op_next = 8; due = t + 12 + secs; jump_next = t + 1.0; tk = 0
        host_gap_until = 0.0; kick_next = t + rng.uniform(1, 3); gap_next = t + rng.uniform(1.5, 4) if gaps else 1e9; stop = None
        while True:
            # the daemon's tick spacing
            tau = t - (began[0] if began[0] is not None else 1e9)
            if spacing == "late2":
                if pend_late == 0 and rng.random() < 1 / 300: pend_late = 2
                dt = float(rng.choice([2.5e-3, 5e-3, 12e-3, 24.9e-3])) if pend_late else DT
                pend_late = max(pend_late - 1, 0)
            else: dt = float(SPACE[spacing](k, rng))
            if late_at is not None and tk < late_at[1] and tau >= late_at[0]: dt = late_at[2]; tk += 1
            k += 1
            if began[0] is not None and prog is not None and due > began[0] + secs: due = began[0] + secs
            op, pose = 0, (0.0,) * 6
            if t >= next_host and stop is None:
                per = 0.0085 if host == "grid" else float(rng.choice([0.006, 0.0085, 0.013, 0.02], p=[.3, .5, .15, .05]))
                if host == "gap" and rng.random() < 1 / 400: per = float(rng.choice([0.03, 0.045, 0.06, 0.1]))
                next_host = max(next_host + per, t)
                if jump and t >= jump_next:
                    law.set_target(rng.uniform(-70, 70, 2)); jump_next = t + rng.uniform(*jump)
                if not mode.ending and t >= due: mode.end()
                p = np.asarray(mode.pose(t, H), float)
                op, pose = 1 | op_next, p; op_next = 0
                if mode.levelled: stop = "hold"; op = 4; host_t = t
            if stop_at is not None and stop is None and tau >= stop_at: stop = "stop"; op = 2; ended = "stop"; host_t = t
            sp, sent, o = e.step(op, pose, dt); t += dt
            if not math.isnan(sent[0]):
                if qp is not None: peak["speed"] = max(peak["speed"], float(np.degrees(np.abs(sent - qp)).max() / dt))
                qp = sent
            peak["read"] = max(peak["read"], o["read"]); peak["stride"] = max(peak["stride"], o["stride"])
            if stop is None and not math.isnan(o["age"]):
                peak["age"] = max(peak["age"], o["age"]); out["neg"] = out.get("neg", 0) + (o["age"] < -1e-12)
                if o["age"] > 0.03: peak["over_margin"] += dt
                if missed is not None and op == 0 and last and last["age"] == o["age"]: out["frozen"] = out.get("frozen", 0) + 1
            if k % 16 == 0:
                H.keep(t, sp)
                m = mode.loop_margin() if stop is None else None
                if m is not None and out.get("margin") is None: out["margin"], out["period"] = m.max_command_age_s, m.period_s
                if stop is None:
                    age_rule.judge(mode, SimpleNamespace(aim_age_ms=None if math.isnan(o["age"]) else o["age"] * 1e3, link_s=t, stream_expired=False))
                    if (why := age_rule.take(mode)) and aged is None: aged = why
            # the plate and the ball
            if t >= kick_next and kicks:
                a = rng.uniform(-math.pi, math.pi); v = v + kicks * np.array([math.cos(a), math.sin(a)]); kick_next = t + rng.uniform(2, 5)
            if kick_at is not None and tau >= kick_at[0]: v = v + np.array(kick_at[1:3]); kick_at = None
            n = max(1, round(dt / DT)); h = dt / n
            f = 1 - math.exp(-h / lag)
            for _ in range(n):
                actual = actual + (sp - actual) * f
                r, p_ = math.radians(actual[3]) + level[0], math.radians(actual[4]) + level[1]
                ax, ay = a_g * math.sin(p_), -a_g * math.sin(r) * math.cos(p_)
                s = math.hypot(v[0], v[1])
                if s > 2:
                    ax -= roll * v[0] / s; ay -= roll * v[1] / s
                elif math.hypot(ax, ay) < a_g * ball.breakaway / ball.radius: v = np.zeros(2); ax = ay = 0.0
                x = x + v * h + 0.5 * np.array([ax, ay]) * h * h; v = v + np.array([ax, ay]) * h
            rr = math.hypot(*x)
            if rr > 120: # a rail, inelastic
                u = x / rr; x = u * 120; vn = v @ u
                if vn > 0: v = v - 1.3 * vn * u; peak["rail"] += 1
            if t >= nextf:
                nextf += 1 / fps; ts = t
                if t >= gap_next: host_gap_until = t + gap; gap_next = t + rng.uniform(2, 5); missed.append(round(t, 3))
                if ts >= host_gap_until:
                    R = pose_rotation(*actual[3:]); c = center + actual[:3] + R @ np.array([*x, cam.plate_top + ball.radius_mm])
                    px = cam.project(c, R); d = cam.diameter(c, R, ball.radius_mm, px) + rng.normal(0, spec.noise_d_px)
                    frames.append(Frame(ts, ts + spec.latency, px + rng.normal(0, spec.noise_px, 2), x.copy(), d_px=d))
            while frames and frames[0].ready <= t:
                fr = frames.popleft()
                if stop is None: mode.frame(fr, H)
            if prog is not None and prog.path is not None and began[0] is not None and 3 < tau < prog.secs - 3:
                off = math.dist(x, prog.path.at(tau)[0]); peak["off"] = max(peak["off"], off)
            if trace: tr.append((t, *sp, *actual[3:5], *x, *sent, o["age"], *pose, op, o["mode"], o["read"], tau, *law.a, dt))
            last = o
            if o["trips"]: ended = "TRIP"; break
            if stop is not None and t - host_t > 0.6:
                stopped_ok = o["mode"] == 0; break
            if t > t0 + secs + 25: ended = "never ended"; break
        if ended != "done": break
    err = e.close()
    out |= {n: last[n] for n in ("exits", "short", "unver", "budget_out", "viol", "expiries", "trips", "refused")}
    out |= {k_: round(v_, 4) for k_, v_ in peak.items()}
    out |= dict(ended=ended, began=began[0] is not None, aged=aged, held=stopped_ok, end_r=round(float(math.hypot(*x)), 1), end_v=round(float(math.hypot(*v)), 1), T=round(t, 1), stderr=err[-200:])
    return (out, np.array(tr)) if trace else out
