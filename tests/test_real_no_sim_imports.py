"""The real machine's modules load no simulator, transitively. The contract `the real machine's modules do not import the simulator` in
pyproject.toml [tool.importlinter] forbids their direct imports of plant, mujoco and coal; what it cannot say is that a lazy import
(one inside a function) reached through other modules loads nothing at run time, so this test imports them in a fresh process and
checks sys.modules. Its module list is the contract's (one owner: pyproject.toml)."""

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "pyproject.toml")  # any Python change can add a simulator import; the module list is read from pyproject.toml
CONTRACT = "the real machine's modules do not import the simulator"
MODULES = next(c["source_modules"] for c in tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["importlinter"]["contracts"]
               if c["name"] == CONTRACT)


def test_the_real_machines_modules_import_without_mujoco_or_coal():
    code = ("import importlib, sys\n"
            f"for m in {MODULES!r}: importlib.import_module(m)\n"
            "print(sorted(m for m in ('mujoco', 'coal') if m in sys.modules))")
    r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", f"a simulator was imported by the real path: {r.stdout.strip()}"


def test_the_real_hubs_freshness_judge_loads_no_simulator():
    """deployinfo.assets() (the hub's state page) judges the built assets in a fresh process: the three checks and the provenance's
    terms run without MuJoCo or coal (source/assetsfresh.py is the one judge; its terms come from host/machine/timing.py and space/terms.py)."""
    # terms_now is called here too: the judge's terms are asked for even when web/assets lacks the files (the check would pass
    # vacuously then), so the timing module's import is what proves the terms ran.
    code = ("import sys\nfrom source import provenance\nfrom host.tools import deployinfo\n"
            "terms = provenance.terms_now('delivery.json') is not None\ndeployinfo.assets()\n"
            "print(terms, 'host.machine.timing' in sys.modules, sorted(m for m in ('mujoco', 'coal') if m in sys.modules))")
    r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "True True []", f"the real hub's judge: terms, host.machine.timing, simulators = {r.stdout.strip()}"
