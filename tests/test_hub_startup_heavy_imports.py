"""The hub's startup does not load scipy.signal (and scipy.stats under it). Importing host.server in a fresh process must leave both out of
sys.modules: they cost ~64 MB of a hub's footprint (measured 12-11, a fresh `import scipy.signal` after numba and scipy.linalg), and only the
brown-noise routine uses them, which imports them when it is run (host/routines/generators/brown.py). A module-level `from scipy import signal`
anywhere on the startup path puts them back; this test fails then (break-on-purpose checked by copying the file back, then restoring it)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # any Python change can add a module-level scipy import on the startup path
HEAVY = ("scipy.signal", "scipy.stats")


def test_importing_the_hub_loads_no_scipy_signal():
    code = f"import sys\nsys.path.insert(0, {str(ROOT)!r})\nimport host.server\nprint(sorted(m for m in {HEAVY!r} if m in sys.modules))"
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", f"the hub's startup loaded {r.stdout.strip()}: a module-level scipy.signal import is back on the startup path"
