"""Reader 1's own faults (none of the author's sixteen) and which shipped test sees them.
usage: uv run --frozen python read1/mut.py c | full NAME... | py I/N       c: ut_prove alone; full: every C unit test; py: the emulator's faults by the test files that name the change"""
import pathlib, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
P, W, S, R, N, D = ("firmware/g474/core/" + x for x in ("fw_prove.c", "fw_power.c", "fw_steps.c", "fw_reads.c", "fw_send.c", "fw_cfg.h"))
C = {
    "control": [],
    "a: the leg's sign left out of where the stroke starts": [(P, "f->cfg.sign[i] * l->target / f->cfg.ratio + l->c", "l->target / f->cfg.ratio + l->c")],
    "b: behind judged on one side only": [(P, "fabs(f->leg[i].target - r)", "(f->leg[i].target - r)")],
    "c: on with the host's clock not begun anew": [(P, "    f->usb_t = f->now;\n", "")],
    "d: on with the old admission state": [(P, "    fw_admit_reset(f);\n", "")],
    "e: the time a leg was unread is caught up at once": [(P, "    f->pv_at = t;\n", ""), (P, "    f->pv_s += dt;", "    f->pv_at = t;\n    f->pv_s += dt;")],
    "f: one time limit for all strokes of an Enable": [(P, "    f->pv_by = f->now + FW_PROVE_CAP;", "    if (!f->pv_tries) f->pv_by = f->now + FW_PROVE_CAP;")],
    "g: the time limit's fault sends no hold": [(P, "        fw_fail(f, m, false);\n        return;", "        fw_fail(f, m, false);\n        f->braked = true;\n        return;")],
    "h: no F5 goes out in the stroke": [(N, "(f->state == FW_ENABLING && f->en_mask != FW_ALL_LEGS)", "(f->state == FW_ENABLING && f->en_mask && f->en_mask != FW_ALL_LEGS)")],
    "i: the limit is 0.45 deg": [(D, "#define FW_PROVE_LAG 0.3 ", "#define FW_PROVE_LAG 0.45 ")],
    "j: a Stop is refused in the stroke": [(W, "return s == FW_ON || s == FW_ENABLING || s == FW_FAULT || s == FW_CLEARING", "return s == FW_ON || (s == FW_ENABLING && f->en_mask) || s == FW_FAULT || s == FW_CLEARING")],
    "k: a leg enabled is not unproven": [(W, "    f->unproven |= mask;\n", "")],
    "l: the follow fault's leg is kept after its zero": [(S, "        f->follow_mask &= ~all;\n", "")],
    "m: F3 0 meets the lag (no F5 where the leg stands)": [(W, "    fw_set_target_all(f); /* held where each stands: the F3 0 meets no lag */\n", "")],
    "n: judged on the way out only": [(R, "    if (fw_proving(f)) fw_prove_got(f, i, r);", "    if (fw_proving(f) && f->pv_s < FW_PROVE_T / 2) fw_prove_got(f, i, r);")],
    "o: leg 5 is never judged": [(R, "    if (fw_proving(f)) fw_prove_got(f, i, r);", "    if (fw_proving(f) && i != 5) fw_prove_got(f, i, r);")],
    "p: the stroke is done in 0.5 s": [(D, "#define FW_PROVE_T 1.5 ", "#define FW_PROVE_T 0.5 ")],
    "q: every leg by the even legs' range": [(P, "fw_q_range(i, &lo, &hi)", "fw_q_range(0, &lo, &hi)")],
    "r: a retry begins with the old late legs and time done": [(P, "    f->pv_s = 0.0;\n", "    if (!f->pv_tries) f->pv_s = 0.0;\n")],
}
K = ["tests/test_enable_proof_emu.py", "tests/test_drive.py", "tests/test_bank.py", "tests/test_sim_stack_parity.py"]
Y = {
    "control": [],
    "A: armed on a drive that is on already": [("host/emu/drivelink.py", "if on and self.one_phase and not self._d.enabled and", "if on and self.one_phase and")],
    "B: no gearbox hold on a one-phase leg (kernel)": [("plant/stepper.py", "I[i, K.ENABLED] * math.isnan(F[i, K.PHASE_OFF])", "I[i, K.ENABLED]")],
    "C: an F3 0 and F3 1 never cure it": [("hw/drive.py", "self.phase_off, self.phase_next = self.phase_next, None", "self.phase_off = self.phase_next")],
    "D: twice as many dead places (kernel)": [("plant/kernel.py", "math.sin(PHASE_PAIRS * (theta - off))", "math.sin(2 * PHASE_PAIRS * (theta - off))")],
    "E: a booted machine never makes the stroke again": [("host/emu/board.py", "    app.prove(True)\n", "")],
    "F: a booted in-process machine never makes the stroke": [("host/emu/cmachine.py", "            self.app.prove(True)\n", "")],
}
MAIN = '#include "ut.h"\nint ut_failures, ut_checks;\nint main(void) { ut_prove(); printf("%d checks, %d failed\\n", ut_checks, ut_failures); return ut_failures ? 1 : 0; }\n'
F = "cc -std=c99 -D_DEFAULT_SOURCE -ffp-contract=off -O2 -Icore -I../common -Itest -Iinclude "
ONE = F + "main_prove.c test/ut_prove.c core/*.c -lm -o prove && ./prove"


def edit(root, es):
    keep = {}
    for f, a, b in es:
        p = pathlib.Path(root, f); s = p.read_text(); keep.setdefault(p, s); assert s.count(a) == 1, (f, a, s.count(a)); p.write_text(s.replace(a, b))
    return keep


def told(name, rc, out):
    built = " checks, " in out or " passed" in out or " failed" in out
    print(f"{'NOT RUN' if not built else ('ok  ' if (rc == 0) == (name == 'control') else 'LIVE')} {name}: rc={rc}", flush=True)
    seen = [x[:190] for x in out.splitlines() if x.startswith(("FAILED", "ERROR")) or "CHECK(" in x or ": error:" in x or "fuzz seed" in x]
    for x in dict.fromkeys(seen[:40]): print("      " + x, flush=True)
    if not built: print(out[-1500:])


def c_case(name, full):
    with tempfile.TemporaryDirectory() as d:
        shutil.copytree("firmware", d + "/firmware", ignore=shutil.ignore_patterns("build*", ".pio"))
        edit(d, C[name])
        g = d + "/firmware/g474"
        if full: cmd = "make -s build/fwtest 2>&1 | tail -5; ls build | head; ./build/fwtest"
        else: pathlib.Path(g, "main_prove.c").write_text(MAIN); cmd = ONE
        r = subprocess.run(["sh", "-c", cmd], cwd=g, capture_output=True, text=True, timeout=280)
    return name, r.returncode, r.stdout + r.stderr


g = sys.argv[1]
if g in ("c", "full"):
    with ThreadPoolExecutor(4) as ex:
        for x in ex.map(lambda n: c_case(n, g == "full"), sys.argv[2:] or C): told(*x)
else:
    i, n = map(int, sys.argv[2].split("/"))
    for name in list(Y)[i::n]:
        keep = edit(".", Y[name])
        try: r = subprocess.run(["uv", "run", "--frozen", "pytest", "-q", "-p", "no:cacheprovider", *K], capture_output=True, text=True)
        finally:
            for p, s in keep.items(): p.write_text(s)
        told(name, r.returncode, r.stdout + r.stderr)
