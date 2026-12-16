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
    assert r.stdout.strip() == "[]", (
        f"the hub's startup loaded {r.stdout.strip()}: a module-level scipy.signal import is back on the startup path"
    )


def test_reading_the_imus_mount_loads_no_cad():
    """`cal status` asks where the IMU sits. Measured from the STEP it brought OCP and scikit-learn into the live hub and held the interpreter
    for 23 s (#807); the hub reads the rig JSON's section."""
    rig = {
        "imu": {"r_mm": [0.0, 60.0, 5.0], "radial": [0.0, 1.0, 0.0], "note": "test"}
    }  # (its own section: lint sees no built products, #881)
    code = f"import sys\nsys.path.insert(0, {str(ROOT)!r})\nfrom host.sense import imumount\nimumount.plate_frame({rig!r})\nprint(sorted(m for m in ('OCP', 'sklearn') if m in sys.modules))"
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", (
        f"the mount's read loaded {r.stdout.strip()}: something measures the STEP in the hub again"
    )
