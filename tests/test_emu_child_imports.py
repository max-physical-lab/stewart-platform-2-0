"""The emulator child loads no collider: host/emu/emulator.py's import graph, in a fresh process, names no `space` module. Its
disturbances pass no Space (host/emu/worldwire.py: Disturber(plant), so the nominal check is not asked), and importing space.runtime
loads the clearance tables and the collider's modules (~9 MB of the child's footprint, 12-11). host/world/world.py imports Space for
its annotation only. Broken variant: the plain import of Space in host/world/world.py loads space.runtime into the child."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_emulator_child_loads_no_space_module():
    code = "import sys\nimport host.emu.emulator\nprint(sorted(m for m in sys.modules if m == 'space' or m.startswith('space.')))"
    r = subprocess.run(
        [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", f"the emulator child's imports load space modules: {r.stdout.strip()}"
