"""The P1.10 gates (10 §3.2, §4): each gate's checks, its human act, its rollback. Pure: the transports are passed in (p110_runner.py)."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

FELIX = "chenliangyu@100.118.39.104"  # felix on the tailnet (CLAUDE.md, xmachine.sh)
OLD_DAEMON_PID = 18708  # the z-wt legs daemon (10 V9): pre-P0 calib.save, owns the serial port
SKIP_PID = 93979  # ident.skiplanding (10 V9)
SERIAL = "/dev/cu.usbmodem11301"
LANE = "stages.py run assets"
OWNER = "com.stewart2.real"
HOST_KEYS = ("legmap", "sign", "turns", "zero", "current_ma")
MAX_GAP_S = 0.5  # H1b: the handover budget (link.max_gap, seconds; the 50 ms watchdog is relaxed to 0.5 s during handover)
TRACK_DEG = 4.0  # H4: tracking error bound (degrees)
EPS_RAD = math.radians(0.05)  # H-P0-2: reading difference bound
JUMP_S = 6.0  # H2: Enable must reach `on` within this
STAGES = ("H0", "H1", "H1a", "H1b", "H2", "H3", "H4", "H5", "H-P0-2")
REPO = Path(__file__).resolve().parent.parent


@dataclass
class Check:
    name: str
    ok: bool | None  # None: not on this machine (skipped)
    measured: str
    expected: str


@dataclass
class Env:
    machine: str  # felix | emu
    hub: str  # real | emu:<port>
    felix_repo: str
    exec_felix: Callable[[str], tuple[int, str]]
    exec_hub: Callable[[list[str]], dict]  # host.client's JSON answer
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], float] = time.monotonic

    @property
    def on_felix(self) -> bool:
        return self.machine == "felix"

    def frame(self) -> dict:
        return self.exec_hub(["frame"])

    def hello(self) -> dict:
        return self.exec_hub(["hello"])


def felix_check(env: Env, name: str, cmd: str, want: Callable[[str, int], tuple[bool, str]], expected: str) -> Check:
    if not env.on_felix:
        return Check(name, None, "not on emu", expected)
    rc, out = env.exec_felix(cmd)
    ok, measured = want(out, rc)
    return Check(name, ok, measured, expected)


def empty(out: str, _rc: int) -> tuple[bool, str]:
    return out.strip() == "", out.strip() or "none"


def six_finite(q) -> bool:
    return isinstance(q, list) and len(q) == 6 and all(isinstance(x, (int, float)) and math.isfinite(x) for x in q)


def power_off(f: dict) -> Check:
    p = f["host"]["power"]
    return Check("power state off (not fault)", p["state"] == "off" and not p["fault"], f"state={p['state']} fault={p['fault'] or 'none'}",
                 "state=off, fault=none")


def link_bad(f: dict) -> Check:
    bad = f["host"]["link"].get("bad")
    return Check("link.bad == 0", bad == 0, f"link.bad={bad}", "0")


def track(f: dict) -> Check:
    qt, q = f["host"].get("qTarget"), f["host"].get("q")
    if not (six_finite(qt) and six_finite(q)):
        return Check("tracking error < 4°", False, "no finite qTarget/q in the frame", f"< {TRACK_DEG:g}°")
    err = max(abs(math.degrees(a - b)) for a, b in zip(qt, q))  # frame angles in rad (the status's unit)
    return Check("tracking error < 4°", err < TRACK_DEG, f"max |qTarget − q| = {err:.2f}°", f"< {TRACK_DEG:g}°")


def move_argv(env: Env, hello: dict) -> list[str]:
    return ["legs", "move", "all", "1", "--peak", "3"] if (hello.get("rig") or "") == "crank-level" else ["move", "--target", "0,0,2,0,0,0", "--speed", "0.2"]


# ---- the gates --------------------------------------------------------------------------------------------------------------------------------


def h0_pre(env: Env) -> list[Check]:
    return [felix_check(env, "old daemon alive (pre-P0 calib.save)", f"ps -p {OLD_DAEMON_PID} -o command= ; true",
                        lambda o, rc: (o.strip() != "", o.strip()[:60] or "gone"), f"pid {OLD_DAEMON_PID} running"),
            felix_check(env, "no calibration writer running", "pgrep -fl '[i]dent.bringup|[c]alcli' ; true", empty, "none")]


def h1_pre(env: Env) -> list[Check]:
    return [felix_check(env, "V9 assets lane ended", "pgrep -fl '[s]tages.py run assets' ; true", empty, "none")]


def h1_checks(env: Env, _st: dict) -> list[Check]:
    h = env.hello()
    cal = ((h.get("machineInfo") or {}).get("calibration") or {})
    kind = h.get("kind")
    want = "real" if env.on_felix else "emu"
    return [felix_check(env, "serial port free", f"lsof {SERIAL} 2>/dev/null ; true", empty, "none"),
            Check("hello kind", kind == want, f"kind={kind}", want),
            power_off(env.frame()),
            Check("calibration legacy (pre-P0 file)", cal.get("legacy") is True if env.on_felix else None,
                  f"legacy={cal.get('legacy')}", "true" if env.on_felix else "not on emu"),
            felix_check(env, "serial.owner names the new hub", "cat ~/sp2-state/run/serial.owner 2>/dev/null ; true",
                        lambda o, rc: (OWNER in o, o.strip()[:80] or "none"), OWNER)]


def h1a_checks(env: Env, _st: dict) -> list[Check]:
    f = env.frame()
    return [Check("six finite crank readings", six_finite(f["host"].get("q")), f"q={f['host'].get('q')}", "six finite values"),
            link_bad(f), power_off(f)]


def h1b_checks(env: Env, _st: dict) -> list[Check]:
    f0 = env.frame()
    env.sleep(60.0)
    f1 = env.frame()
    gap = f1["host"]["link"].get("max_gap")
    return [link_bad(f0), link_bad(f1), power_off(f0), power_off(f1),
            Check("largest status gap ≤ 0.5 s", gap is not None and gap <= MAX_GAP_S, f"max_gap={gap} s", f"≤ {MAX_GAP_S:g} s")]


def h2_checks(env: Env, _st: dict) -> list[Check]:
    start = env.now()
    while True:
        f = env.frame()
        p = f["host"]["power"]
        if p["state"] == "on":
            return [Check("Enable reaches on within 6 s", not p["fault"], f"state=on after {env.now() - start:.1f} s fault={p['fault'] or 'none'}",
                          f"on within {JUMP_S:g} s, no jump")]
        if p["fault"] or env.now() - start > JUMP_S:
            return [Check("Enable reaches on within 6 s", False, f"state={p['state']} fault={p['fault'] or 'none'} after {env.now() - start:.1f} s",
                          f"on within {JUMP_S:g} s, no jump")]
        env.sleep(1.0)


def h3_checks(env: Env, _st: dict) -> list[Check]:
    return [power_off(env.frame())]


def h4_checks(env: Env, _st: dict) -> list[Check]:
    env.sleep(10.0)
    return [track(env.frame())]


def h5_checks(env: Env, _st: dict) -> list[Check]:
    env.sleep(10.0)
    return [track(env.frame())]


def hp02_checks(env: Env, st: dict) -> list[Check]:
    before = st["snap"]
    after = env.exec_hub(["cal", "status"])
    rev1 = after.get("rev")
    diff = env.exec_hub(["cal", "diff", str(before["rev"]), str(rev1)])
    keys = sorted(diff)
    nonhost = [k for k in keys if k not in HOST_KEYS]
    q0, q1 = before["q"], env.frame()["host"].get("q")
    dq = max(abs(a - b) for a, b in zip(q0, q1)) if six_finite(q0) and six_finite(q1) else float("nan")
    return [Check("rev +2", rev1 == before["rev"] + 2, f"rev {before['rev']} → {rev1}", f"{before['rev'] + 2}"),
            Check("turns unchanged", "turns" not in diff and after.get("turns") == before["turns"], f"turns changed keys: {[k for k in keys if k == 'turns'] or 'none'}",
                  "unchanged"),
            Check("non-host keys bit-identical", not nonhost, f"changed non-host keys: {nonhost or 'none'}", "none"),
            Check("reading difference < 0.05°", dq < EPS_RAD, f"max |Δq| = {math.degrees(dq):.4f}°" if dq == dq else "no finite readings",
                  "< 0.05°")]


# ---- the stage table: (name, pre, checks, human act or None, rollback) ------------------------------------------------------------------


def rollback_for(name: str, env: Env, st: dict) -> str:
    rig = "gui/$(id -u)/com.stewart2.real"
    return {
        "H0": "no rollback: H0 is the standing rule (no new writer on felix)",
        "H1": f"launchctl bootout {rig}  →  lsof {SERIAL} must be empty  →  felix nohup ~/tmp/sp2/bin/lg start  (z-wt kept 7 days)",
        "H1a": "close the drive 24 V",
        "H1b": "close the drive 24 V (warm-up only while the drives are off)",
        "H2": "power stop (the hub's Stop)",
        "H3": "not applicable (H3 is the release itself)",
        "H4": "Stop (power stop)",
        "H5": "Stop (power stop)",
        "H-P0-2": f"cal restore {st.get('snap', {}).get('rev', '<rev before>')} --expect-rev <current rev>  (machine off)",
    }[name]


def act_for(name: str, env: Env, st: dict) -> str:
    hello = env.hello() if name in ("H4", "H5") else {}
    if name == "H1" and not env.on_felix:
        return f"Emulator rehearsal: the emulator hub at {env.hub} is running (you started it); no felix steps apply."
    return {
        "H0": "",
        "H1": ("Preconditions you confirm: EA-RC green on this sha; U1 and U13 answered. Then runbook §4.1 steps 4–7, by you or the agent after your go-ahead: kill -INT 93979 (skiplanding); felix ~/tmp/sp2/bin/lg quit "
               "(never SIGTERM, V12); cp (not mv) ~/tmp/sp2/calibration.current.json → ~/sp2-state/calibration.json, compare sha256; "
               "calimport (real run); deploy/install.sh real; start com.stewart2.real. Put the rig and platform at pose 0 or on blocks; "
               "hand on the drive switch (§3.1)."),
        "H1a": "Open the drive 24 V now. If the status shows a fault, `power clear` and wait until the G474 reads off.",
        "H1b": ("24 V stays on, not enabled. Trigger the plant warm-up by restarting the owner: "
                f"felix launchctl kickstart -k {'gui/$(id -u)/com.stewart2.real'}  (emu: restart the emulator)."),
        "H2": "In the playground, press Enable. It must reach on within 6 s, with no jump fault.",
        "H3": "Two-step Release, with the platform at pose 0.",
        "H4": f"Watch, in the room: `host.client --hub {env.hub} {' '.join(move_argv(env, hello))}`  (the reply must reach the target)" if hello else "",
        "H5": f"Say yes in the chat. The agent then repeats the same move through host.client: `{' '.join(move_argv(env, hello))}`." if hello else "",
        "H-P0-2": ("The empty keep-proportion rezero (§3.2 H-P0-2): the playground's keep-proportions control, with no change to the reading. "
                   "The CLI has no --keep-fraction flag yet: this step stays a human act until it does."),
    }[name]


def wants_human(name: str) -> bool:
    return name in ("H1", "H1a", "H1b", "H2", "H3", "H4", "H5", "H-P0-2")


PRE = {"H0": h0_pre, "H1": h1_pre}
CHECKS = {"H0": lambda env, st: [], "H1": h1_checks, "H1a": h1a_checks, "H1b": h1b_checks, "H2": h2_checks, "H3": h3_checks,
          "H4": h4_checks, "H5": h5_checks, "H-P0-2": hp02_checks}
SNAP = {"H-P0-2": lambda env: {"rev": env.exec_hub(["cal", "status"]).get("rev"),
                             "turns": env.exec_hub(["cal", "status"]).get("turns"), "q": env.frame()["host"].get("q")}}


