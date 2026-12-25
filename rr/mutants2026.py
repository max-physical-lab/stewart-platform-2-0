"""Mutants of #2025 and #2026: each edit must turn at least one of the named tests red. Usage: python rr/mutants2026.py [name...]  (a clean checkout)."""

import pathlib
import subprocess
import sys

R = "host/safety/powerrules.py"
S = "host/served/realsession.py"
C = "host/client/cli.py"
A = "host/client/api.py"
RULES = ["tests/test_powerrules.py", "tests/test_realsession_safety.py"]
CLIENT = ["tests/test_client_stop_result.py"]
M = {
    "clean-rules": (None, "", "", RULES),
    "clean-client": (None, "", "", CLIENT),
    "never-asked": (R, "if c.back is not None and c.leg not in c.back and not v.qok >> c.leg & 1:", "if False:", RULES),
    "known-angle-too": (R, " and not v.qok >> c.leg & 1:", ":", RULES),
    "no-report-is-silence": (R, "if c.back is not None and c.leg not in c.back and", "if c.leg not in (c.back or ()) and", RULES),
    "inverted": (R, "c.leg not in c.back and", "c.leg in c.back and", RULES),
    "hub-does-not-pass-it": (S, 'powerrules.Ctx("real", leg=leg, back=back)', 'powerrules.Ctx("real", leg=leg)', RULES),
    "hub-asks-only-in-a-wait": (S, 'back = self.machine.status().back if action == "reboot" else None',
                                'back = self.machine.status().back if action == "reboot" and self.waiting is not None else None', RULES),
    "can-list-does-not-pass-it": (R, 'Ctx(c.kind, leg=leg, back=back)', "Ctx(c.kind, leg=leg)", RULES),
    "other-code": (R, '"no_motor_power",\n            f"reboot: leg', '"wrong_state",\n            f"reboot: leg', RULES),
    "job-of-the-first-plan": (A, 'self.planned[-1].get("job")', 'self.planned[0].get("job")', CLIENT),
    "job-missing-on-a-cut-line": (C, 'f"{type(e).__name__}: {e}{ask}", state, job=job)', 'f"{type(e).__name__}: {e}{ask}", state)', CLIENT),
    "job-missing-on-a-timeout": (C, 'f"{e}{ask}", state, job=job)', 'f"{e}{ask}", state)', CLIENT),
    "job-missing-on-ctrl-c": (C, "            state,\n            job=job,\n", "            state,\n", CLIENT),
    "no-word-of-the-job": (C, 'ask = "" if job is None else f"; `job {job}` says what became of the move"', 'ask = ""', CLIENT),
}
bad = 0
for name in sys.argv[1:] or M:
    path, old, new, tests = M[name]
    keep = None
    if path:
        p = pathlib.Path(path)
        keep = p.read_text()
        assert keep.count(old) == 1, (name, keep.count(old))
        p.write_text(keep.replace(old, new))
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests], capture_output=True, text=True)
    if keep is not None:
        p.write_text(keep)
    want = 0 if path is None else 1
    ok = r.returncode == want
    bad += not ok
    red = [ln[7:].split(" - ")[0].split("::")[-1] for ln in r.stdout.splitlines() if ln.startswith("FAILED")]
    print("ok " if ok else "BAD", name, "rc", r.returncode, r.stdout.strip().splitlines()[-1], "|", "; ".join(red)[:400], flush=True)
print("mutants not as wanted:", bad)
sys.exit(bool(bad))
