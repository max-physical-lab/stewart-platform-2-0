"""Throwaway (#341): the check stroke's tests on the fix (control: green) and on a mutant of each place (each must be red).
usage: uv run --frozen python probe4/mut_prove.py c | emu I/N | host I/N
  c     firmware/g474/test/ut_prove.c alone against the core, four at a time, each in a copy of firmware/
  emu   tests/test_enable_proof_emu.py on the emulated board built from the mutated core (the control is in part 0)
  host  the emulated drive, the client, the scan, the texts and the page, each by the test that names it (part 0 has the control)"""
import pathlib, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
P, W, S, R, N, D, U = ("firmware/g474/core/" + x for x in ("fw_prove.c", "fw_power.c", "fw_steps.c", "fw_reads.c", "fw_send.c", "fw_cfg.h", "fw_core.h"))
C = {
    "control": (),
    "way outward": (P, "/ 2 ? -FW_PROVE_DEG : FW_PROVE_DEG", "/ 2 ? FW_PROVE_DEG : -FW_PROVE_DEG"),
    "no leg judged": (P, "if (!(behind > FW_PROVE_LAG)) return;", "return;"),
    "every drive enabled again": (P, "fw_reenable_legs(f, f->now, 1u << i);", "fw_reenable_legs(f, f->now, FW_ALL_LEGS);"),
    "no limit of tries": (P, "if (f->pv_tries < FW_PROVE_TRIES) {", "if (1) {"),
    "tries never begin anew": (W, "    f->pv_tries = 0;\n", ""),
    "the fault names no leg to start at": (P, "    fw_fail_defer(f, m, i);\n", "    fw_fail(f, m, false);\n"),
    "ends where the retry began": (P, "        if (!f->pv_tries) l->pv_home = at;\n", "        l->pv_home = at;\n"),
    "a retry starts with a jump": (P, " + f->leg[i].pv_off * left", ""),
    "goes on over a late read": (P, "    if (stale) return;\n", ""),
    "no time limit": (P, "    if (t > f->pv_by) {", "    if (0) {"),
    "the time limit names every leg": (P, "    f->pv_late |= stale;\n", "    f->pv_late = FW_ALL_LEGS;\n"),
    "no stroke after a Stop or a fault in it": (W, "f->state = f->unproven ? FW_ENABLING : FW_ON;", "f->state = FW_ON;"),
    "a stroke at every resume": (P, "    f->unproven = 0;\n", ""),
    "a cleared leg counts as proven": (S, "            f->unproven |= 1u << i;", "            "),
    "on without a stroke": (S, "        fw_prove_start(f);\n", "        f->state = FW_ON;\n        f->usb_t = f->now;\n        f->unproven = 0;\n"),
    "the leg's sign left out": (P, "f->cfg.sign[i] * l->target / f->cfg.ratio", "l->target / f->cfg.ratio"),
    "the first TARGET counts from the Enable": (P, "    f->unproven = 0;\n    fw_admit_reset(f);\n", "    f->unproven = 0;\n"),
    "one time limit for the whole Enable": (P, "    f->pv_by = f->now + FW_PROVE_CAP;\n", "    if (!f->pv_tries) f->pv_by = f->now + FW_PROVE_CAP;\n"),
    "the time limit's fault holds nothing": (P, "        fw_fail(f, m, false);\n        return;\n", "        fw_fail(f, m, false);\n        f->braked = true;\n        return;\n"),
    "F3 0 meets the lag": (W, "    fw_set_target_all(f); /* held where each stands: the F3 0 meets no lag */\n", ""),
    "judged only on the way out": (R, "    if (fw_proving(f)) fw_prove_got(f, i, r);", "    if (fw_proving(f) && f->pv_s < FW_PROVE_T / 2) fw_prove_got(f, i, r);"),
    "leg 5 is never judged": (R, "    if (fw_proving(f)) fw_prove_got(f, i, r);", "    if (fw_proving(f) && i != 5) fw_prove_got(f, i, r);"),
    "the fault's text holds the separator of causes": (P, "deg behind, in this Enable", "deg behind; in this Enable"),
    "half the stroke": (P, "w = 4.0 * u * (1.0 - u), left", "w = 2.8 * u * (1.0 - u), left"),
}
H = {
    "control": (),
    "power waits as before for an Enable": ("host/client/api.py", "POWER_WAIT.get(action, POWER_S) if timeout is None", "POWER_S if timeout is None"),
    "an enabling machine is told to be enabled": ("host/served/realsession.py", 'if state == "enabling" else "Enable it first"', 'if state == "no such" else "Enable it first"'),
    "the scan counts no second stroke": ("host/analysis/followscan.py", "        out.enables_again += 1\n", "        pass\n"),
    "the scan does not know the check's fault": ("host/analysis/followscan.py", "if m := CHECK_TEXT.match(text):", "if m := FOLLOW_TEXT.match(text):"),
    "the texts name another distance": ("host/contract/verbtable.py", "first move the plate about 3 mm", "first move the plate about 1 mm"),
    "the page does not say it": ("web/control/power.js", "From off, the plate first moves about 3 mm and back", "The motors come on"),
    "the client waits for one stroke only": ("host/client/api.py", '(1 + const("PROVE_TRIES"))', "1"),
    "Calibrate's Stop does not wait for the Enable": ("host/served/recalibrate.py", 'state not in ("fault", *PASSING)', 'state != "fault"'),
    "Calibrate waits a new fault out": ("host/served/recalibrate.py", 'if st.state == "fault" and left:', "if False:"),
    "the simulated H5 does not wait for on": ("ident/step_can.py", 'while machine.status().state != "on":', "while False:"),
    "the emulated board never checks after its boot": ("host/emu/board.py", "    app.prove(True)\n", ""),
    "the in-process machine never checks after its boot": ("host/emu/cmachine.py", "            self.app.prove(True)\n", ""),
    "the page says it while a trip is cleared too": ("web/control/power.js", "p0?.state === ENABLING", "PASSING.includes(p0?.state)"),
    "one phase: an F3 1 to a drive that is on uses it up": ("host/emu/drivelink.py", " and not self._d.enabled and ", " and "),
    "one phase: full torque": ("hw/drive.py", "    return a * s * s\n", "    return a\n"),
    "one phase: F3 0 does not end it": ("hw/drive.py", "self.enabled, self.phase_off = False, None", "self.enabled = False"),
    "one phase: the kernel's torque is full": ("plant/kernel.py", "    return a * s * s\n", "    return a\n"),
}

ENABLE = "tests/test_enable_proof_emu.py"
BY = {  # host: which test sees it
    "power waits as before for an Enable": "tests/test_client_power_wait.py",
    "an enabling machine is told to be enabled": "tests/test_require_on_settle.py",
    "the scan counts no second stroke": "tests/test_followscan.py",
    "the scan does not know the check's fault": "tests/test_followscan.py",
    "the texts name another distance": ENABLE,
    "the page does not say it": "tests/control_busy_commands.test.mjs",
    "the client waits for one stroke only": "tests/test_client_power_wait.py",
    "Calibrate's Stop does not wait for the Enable": "tests/test_recalibrate.py",
    "Calibrate waits a new fault out": "tests/test_recalibrate.py",
    "the simulated H5 does not wait for on": "tests/test_ident_bringup.py",
    "the emulated board never checks after its boot": "tests/test_recalibrate.py",
    "the in-process machine never checks after its boot": "tests/test_cmachine.py",
    "the page says it while a trip is cleared too": "tests/control_busy_commands.test.mjs",
    "one phase: an F3 1 to a drive that is on uses it up": "tests/test_emu_drivelink.py",
    "one phase: full torque": "tests/test_drive.py",
    "one phase: F3 0 does not end it": "tests/test_drive.py",
    "one phase: the kernel's torque is full": "tests/test_bank.py",
}
MAIN = """#include "ut.h"
int ut_failures, ut_checks;
int main(void) { ut_prove(); printf("%d checks, %d failed\\n", ut_checks, ut_failures); return ut_failures ? 1 : 0; }
"""
CC = "cc -std=c99 -D_DEFAULT_SOURCE -ffp-contract=off -O2 -Icore -I../common -Itest -Iinclude main_prove.c test/ut_prove.c core/*.c -lm -o prove && ./prove"


def change(root, c):
    p = pathlib.Path(root, c[0]); keep = p.read_text()
    assert keep.count(c[1]) == 1, (c, keep.count(c[1]))
    p.write_text(keep.replace(c[1], c[2]))
    return p, keep


def told(name, rc, out):
    want = (rc == 0) == (name == "control")
    lines = [x[:200] for x in out.splitlines() if x.startswith(("FAILED", "ERROR", "✖")) or "CHECK(" in x or ": error:" in x or " checks, " in x or " passed" in x or " failed" in x]
    built = " checks, " in out or " passed" in out or " failed" in out or "tests " in out  # (a mutant that does not compile, or a test that never ran, proves nothing)
    ok = want and built
    print(f"{'ok  ' if ok else 'LIVE' if built else 'NOT RUN'} {name}: rc={rc}", *["     " + x for x in lines[:3] + lines[-1:]], sep="\n", flush=True)
    return ok


def c_case(item):
    name, c = item
    with tempfile.TemporaryDirectory() as d:
        shutil.copytree("firmware", d + "/firmware", ignore=shutil.ignore_patterns("build*", ".pio"))
        if c:
            change(d, c)
        pathlib.Path(d, "firmware/g474/main_prove.c").write_text(MAIN)
        r = subprocess.run(["sh", "-c", CC], cwd=d + "/firmware/g474", capture_output=True, text=True, timeout=240)
    return name, r.returncode, r.stdout + r.stderr


def py_case(name, c, tests):
    p = keep = None
    if c:
        p, keep = change(".", c)
    try:
        got = [subprocess.run(["sh", "tools/test-one.sh", t], capture_output=True, text=True) for t in tests]
    finally:
        if p:
            p.write_text(keep)
    return name, max(r.returncode for r in got), "".join(r.stdout + r.stderr for r in got)


group, part = sys.argv[1], [int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "0/1").split("/")]
if group == "c":
    with ThreadPoolExecutor(4) as ex:
        res = [told(*x) for x in ex.map(c_case, C.items())]
else:
    if group == "emu":
        cases = [(k, C[k], [ENABLE]) for k in ("control", "no leg judged", "ends where the retry began", "on without a stroke")]
    else:
        cases = [(k, c, sorted(set(BY.values())) if k == "control" else [BY[k]]) for k, c in H.items()]
    res = [told(*py_case(*x)) for x in cases[part[0] :: part[1]]]
print(f"{len(res)} cases, not as they must be: {res.count(False)}")
sys.exit(res.count(False) > 0)
