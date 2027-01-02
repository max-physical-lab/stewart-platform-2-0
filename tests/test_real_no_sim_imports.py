"""The real machine's modules load no simulator, transitively. The contract `the real machine's modules do not import the simulator` in
pyproject.toml [tool.importlinter] forbids their direct imports of plant, mujoco and coal; what it cannot say is that a lazy import
(one inside a function) reached through other modules loads nothing at run time, so this test imports them in a fresh process and
checks sys.modules. Its module list is the contract's (one owner: pyproject.toml)."""

import subprocess
import sys
import tomllib
from pathlib import Path

from core import paths

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = (
    "*.py",
    "pyproject.toml",
)  # any Python change can add a simulator import; the module list is read from pyproject.toml
CONTRACT = "the real machine's modules do not import the simulator"
# what loads the simulator: the libraries, and the emulator's modules that build and load its C core (hwc/motor/emu/lib.py: a cc and a
# CDLL) or its plant. Their names in sys.modules after the real modules import are a violation.
SIMULATOR = (
    "mujoco",
    "coal",
    "host.emu.corebuild",
    "hwc.motor.emu.lib",
    "host.emu.applib",
    "host.emu.board",
    "host.emu.cmachine",
    "host.emu.emulator",
    "host.emu.plants",
    "hwc.motor.emu.world",
)
MODULES = next(
    c["source_modules"]
    for c in tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["importlinter"]["contracts"]
    if c["name"] == CONTRACT
)


# a fresh process sees what this one does: under the lint no built products (tests/conftest.py SP2_ASSETS_DIR)
ASSETS_AS_HERE = "import pathlib\nfrom core import paths\npaths.ASSETS = pathlib.Path(%r)\n" % str(paths.ASSETS)


def test_the_real_machines_modules_load_no_simulator():
    code = (
        ASSETS_AS_HERE
        + f"import importlib, sys\nfor m in {MODULES!r}: importlib.import_module(m)\nprint(sorted(m for m in {SIMULATOR!r} if m in sys.modules))"
    )
    r = subprocess.run(
        [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", f"a simulator was loaded by the real path's modules: {r.stdout.strip()}"


def test_the_real_hubs_freshness_judge_loads_no_simulator():
    """deployinfo.assets() (the hub's state page) judges the built assets in a fresh process: the three checks and the provenance's
    terms run without MuJoCo or coal (source/assetsfresh.py is the one judge; its terms come from host/machine/timing.py and space/terms.py)."""
    # terms_now is called here too: the judge's terms are asked for even when web/assets lacks the files (the check would pass
    # vacuously then), so the timing module's import is what proves the terms ran.
    code = ASSETS_AS_HERE + (
        "import sys\nfrom source import provenance\nfrom host.tools import deployinfo\n"
        "terms = provenance.terms_now('delivery.json') is not None\ndeployinfo.assets()\n"
        f"print(terms, 'host.machine.timing' in sys.modules, sorted(m for m in {SIMULATOR!r} if m in sys.modules))"
    )
    r = subprocess.run(
        [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "True True []", (
        f"the real hub's judge: terms, host.machine.timing, simulators = {r.stdout.strip()}"
    )
