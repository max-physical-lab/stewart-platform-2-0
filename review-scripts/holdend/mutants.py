"""Mutants of the lines train-1228-holdend changed: each must be red, and the names of the tests that saw it are printed."""

import pathlib
import re
import subprocess
import sys

IDLE, CERT = "host/served/idlepark.py", "host/safety/certify.py"
GUARD = "leasing.holder(self.live) or (ENDING if self.hold_id is not None else None)"
BRANCH = "        if self.waits_for is not None:\n            self.since = None\n"
CANCEL = "            if why is not None:\n                self.why, self.code = why, code\n            self.stopped = True"
M = {
    "guard-gone": (IDLE, GUARD, "leasing.holder(self.live)"),
    "guard-inverted": (IDLE, "self.hold_id is not None else None)", "self.hold_id is None else None)"),
    "guard-always": (IDLE, GUARD, "leasing.holder(self.live) or ENDING"),
    "guard-hides-the-holder": (IDLE, GUARD, "ENDING if self.hold_id is not None else leasing.holder(self.live)"),
    "holder-forgotten": (IDLE, GUARD, "ENDING if self.hold_id is not None else None"),
    "words-empty": (IDLE, 'ENDING = "a hold on the bench has just ended"', 'ENDING = ""'),
    "wait-said-is-lost": (IDLE, BRANCH, BRANCH.replace("self.since = None", "self.since = self.after = None")),
    "clock-goes-on": (IDLE, BRANCH, "        if self.waits_for is not None:\n"),
    "flag-first": (CERT, CANCEL, "            self.stopped = True\n            if why is not None:\n                self.why, self.code = why, code"),
    "flag-between": (CERT, CANCEL, "            if why is not None:\n                self.why = why\n            self.stopped = True\n            if why is not None:\n                self.code = code"),
    "flag-only-with-words": (CERT, CANCEL, CANCEL.replace("            self.stopped", "                self.stopped")),
    "flag-never": (CERT, CANCEL, CANCEL.replace("self.stopped = True", "pass")),
    "code-dropped": (CERT, CANCEL, CANCEL.replace("= why, code", "= why, None")),
}
TESTS = ["tests/test_idlepark.py", "tests/test_certify_watch.py", "tests/test_move_save_window.py", "tests/test_leasing.py"]


def tests() -> tuple[int, list[str]]:
    r = subprocess.run(
        ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "--timeout=120", "-k", "not through_the_hub", *TESTS],
        capture_output=True, text=True, timeout=900,
    )
    print(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-400:], flush=True)
    return r.returncode, re.findall(r"^FAILED (\S+)", r.stdout, re.M)


rc, red = tests()
if rc:
    sys.exit(f"the unchanged code is red: {red}")
alive = []
for name, (path, old, new) in M.items():
    p = pathlib.Path(path)
    text = p.read_text()
    assert text.count(old) == 1, (name, text.count(old))
    p.write_text(text.replace(old, new))
    try:
        rc, red = tests()
    finally:
        p.write_text(text)
    print(f"{'killed' if rc == 1 else 'ALIVE' if rc == 0 else f'rc {rc}'}  {name}: {', '.join(t.split('::')[-1] for t in red[:6])}", flush=True)
    alive += [name] if rc != 1 else []
sys.exit(f"alive or broken: {alive}" if alive else 0)
