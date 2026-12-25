"""Reader's mutants of #2026 (throwaway). python rr/gfr_mut.py K/N: runs its share, four at a time, each in its own copy of the checkout."""

import pathlib
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

R, S = "host/safety/powerrules.py", "host/served/realsession.py"
F, P, T, H, M = "host/served/realframe.py", "host/rtclient/protocol.py", "host/served/realreport.py", "host/session/hostframe.py", "host/rtclient/machine.py"
FAST = [f"tests/test_{x}.py" for x in (
    "powerrules", "realsession_safety", "report_next", "frame_builders", "realpowerup", "reprobe", "waiting_report", "power_verb", "power_dispatch",
    "realturn", "rtclient_telemetry_golden", "realframe_mode", "machine_link_states", "real_client", "reboot_limit", "recalibrate_boot", "powerview")]
SLOW = [f"tests/test_{x}.py" for x in ("continuity_emu", "realturn_emu", "reboot_limit_emu", "client_hub", "playframe")]
ASK = 'back = self.machine.status().back if action == "reboot" else None'
SIL = 'if action == "reboot" and (no := _reboot_no(v, c)) is not None and no.code == "no_motor_power":\n        return no\n    '
CALL = "r, legs = _reboot_can(v, c, waiting, back)"
STEP = "_reboot_can(at_rest, c, waiting, back)[1]"
FRAME_CAN = "h, s.machine, spec.kind, run.failed, waiting=s.waiting, back=st.back\n"
FRAME_NEXT = "            waiting=s.waiting,\n            back=st.back,\n        )\n        t, mode"
MUT = {
    "clean": [],
    "any-answer-will-do": [(R, "c.leg not in c.back and not v.qok", "not c.back and not v.qok")],
    "silence-said-before-the-link": [(R, "if (no := _unreachable_no(action, v)) is not None:", SIL + "if (no := _unreachable_no(action, v)) is not None:")],
    "silence-said-before-the-supply": [(R, 'if supply_off(v) and action in (', SIL + 'if supply_off(v) and action in (')],
    "silence-said-before-the-state": [(R, "if v.state not in STATES[action]:\n        return _no(", SIL + "if v.state not in STATES[action]:\n        return _no(")],
    "leg-out-of-range": [(R, "if c.leg is None or not 0 <= c.leg < N:", "if c.leg is None:")],
    "angle-of-leg-0": [(R, "and not v.qok >> c.leg & 1:", "and not v.qok & 1:")],
    "wrong-leg-named": [(R, "f\"reboot: leg {c.leg}'s drive does", "f\"reboot: leg {c.leg + 1}'s drive does")],
    "wait-takes-any-answer": [(R, "back is not None and leg in back)", "bool(back))")],
    "can-without-a-wait-forgets": [(R, CALL, "r, legs = _reboot_can(v, c, waiting, back if waiting else None)")],
    "next-without-a-wait-forgets": [(R, STEP, "_reboot_can(at_rest, c, waiting, back if waiting else None)[1]")],
    "drive-on-offered-without-a-wait": [(R, "for i in reboot_legs(v)}", "for i in (reboot_legs(v) if waiting or back is None else [k for k in range(N) if v.state in STATES['reboot'] and not v.qok >> k & 1])}")],
    "other-states-without-a-wait": [(R, "for i in reboot_legs(v)}", "for i in (reboot_legs(v) if waiting or back is None or v.state != 'stopped' else list(back))}")],
    "hub-keeps-the-first-answer": [(S, ASK, '_b = self.__dict__.setdefault("_b", self.machine.status().back)\n        back = _b if action == "reboot" else None')],
    "hub-has-every-leg": [(S, ASK, 'back = tuple(range(6)) if action == "reboot" else None')],
    "frame-can-forgets": [(F, FRAME_CAN, "h, s.machine, spec.kind, run.failed, waiting=s.waiting\n")],
    "frame-next-forgets": [(F, FRAME_NEXT, FRAME_NEXT.replace("            back=st.back,\n", ""))],
    "report-next-forgets": [(T, "        waiting=s.waiting,\n        back=st.back,\n    )", "        waiting=s.waiting,\n    )")],
    "builder-can-forgets": [(H, "powerrules.Ctx(kind), waiting, back)\n    )", "powerrules.Ctx(kind), waiting)\n    )")],
    "builder-next-forgets": [(H, "powerrules.Ctx(kind), waiting, back\n    )", "powerrules.Ctx(kind), waiting\n    )")],
    "status-drops-it": [(M, "            snap.board_off_s,\n            snap.back,", "            snap.board_off_s,\n            None,")],
    "old-board-means-nobody": [(P, "if (bb & 0x80) else None", "if (bb & 0x80) else ()")],
    "flag-ignored": [(P, "if (bb >> i) & 1) if (bb & 0x80) else None", "if (bb >> i) & 1)")],
    "leg-bits-shifted": [(P, "if (bb >> i) & 1)", "if (bb >> (i + 1)) & 1)")],
}


def pytest(d, tests, t):
    return subprocess.run(["timeout", str(t), sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *tests],
                          capture_output=True, text=True, cwd=d)


def line(r):
    red = [ln[7:].split(" - ")[0].split("::")[-1] for ln in r.stdout.splitlines() if ln.startswith(("FAILED", "ERROR "))]
    last = r.stdout.strip().splitlines()[-1:] or [r.stderr[-200:]]
    return f"rc {r.returncode} {last[0]} | {'; '.join(red)[:260]}"


def one(name):
    t0 = time.time()
    d = pathlib.Path("/tmp/gfr") / name
    d.parent.mkdir(exist_ok=True)
    subprocess.run(["cp", "-r", "--reflink=auto", ".", str(d)], check=True)
    for path, old, new in MUT[name]:
        p = d / path
        text = p.read_text()
        assert text.count(old) == 1, (name, path, text.count(old))
        p.write_text(text.replace(old, new))
    fast = pytest(d, FAST, 120)
    out = f"{name}: fast {line(fast)}"
    if fast.returncode == 0:
        out += f"\n   {name}: slow {line(pytest(d, SLOW, 170))}"
    subprocess.run(["rm", "-rf", str(d)], check=False)
    print(f"{out} [{time.time() - t0:.0f} s]", flush=True)


k, n = map(int, sys.argv[1].split("/"))
names = list(MUT)
with ThreadPoolExecutor(4) as ex:
    list(ex.map(one, names[k - 1 :: n]))
