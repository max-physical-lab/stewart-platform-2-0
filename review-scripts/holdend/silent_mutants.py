"""Mutants of powerview.fastest_crank (#1968): each must be red, and the names of the tests that saw it are printed."""

import pathlib
import re
import subprocess
import sys

P = pathlib.Path("host/safety/powerview.py")
LOOK = "reads, mag = np.isfinite(enc.t), np.abs(enc.qd)"
INF = "if (reads & ~np.isfinite(mag)).any():"
END = "return float(mag[reads].max()) if reads.any() else None"
M = {
    "old-filter": (END, "return float(mag[np.isfinite(mag)].max()) if np.isfinite(mag).any() else None"),
    "every-leg-reads": (LOOK, "reads, mag = np.isfinite(enc.qd), np.abs(enc.qd)"),
    "first-read-counts-as-rest": (INF, "mag = np.nan_to_num(mag)\n    if False:"),
    "a-silent-leg-is-unknown": (INF, "if (~np.isfinite(mag)).any():"),
    "a-silent-leg-is-inf": (INF, "if (~np.isfinite(mag)).any() or not reads.all():"),
    "silent-legs-only": (END, "return float(mag[~reads].max()) if (~reads).any() else None"),
    "all-must-read": (END, END.replace("reads.any()", "reads.all()")),
    "none-is-zero": (END, END.replace("else None", "else 0.0")),
    "sign-kept": (LOOK, LOOK.replace("np.abs(enc.qd)", "np.array(enc.qd)")),
    "slowest": (END, END.replace(".max()", ".min()")),
}


def tests() -> tuple[int, list[str]]:
    r = subprocess.run(
        ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_powerview.py", "tests/test_session_ready.py"],
        capture_output=True, text=True, timeout=600,
    )
    print(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-400:], flush=True)
    return r.returncode, re.findall(r"^FAILED (\S+)", r.stdout, re.M)


rc, red = tests()
if rc:
    sys.exit(f"the unchanged code is red: {red}")
alive, text = [], P.read_text()
for name, (old, new) in M.items():
    assert text.count(old) == 1, (name, text.count(old))
    P.write_text(text.replace(old, new))
    try:
        rc, red = tests()
    finally:
        P.write_text(text)
    print(f"{'killed' if rc == 1 else 'ALIVE' if rc == 0 else f'rc {rc}'}  {name}: {', '.join(t.split('::')[-1] for t in red[:6])}", flush=True)
    alive += [name] if rc != 1 else []
sys.exit(f"alive or broken: {alive}" if alive else 0)
