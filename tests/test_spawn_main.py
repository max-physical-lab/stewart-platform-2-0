"""A spawn child imports its target, not the hub. multiprocessing's spawn re-imports the parent's __main__ by name in every child before the
target runs; for `python -m host.server` that is the whole hub (inspect's child measured 195 MB where its own work is ~118 MB, 12-10).
host/server.py `main()` clears what names __main__ to the spawn (hwc.serve.lifecycle `spawn_skips_main`). This test runs an entry of the same shape
(`python -m <module>` whose main calls host.server.main, here with --check so that it serves nothing) and spawns a child from it: the child
must not have loaded host.server. Breaking the call in main() makes the child load it, and this test fails."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENTRY = """\
import multiprocessing as mp
import sys

from host import server  # the hub's import closure at module level, as host/server.py holds it
import kidmod


def run():
    sys.argv = ["host.server", "--check", "--machine", "emu"]
    try:
        server.main()
    except SystemExit:
        pass  # --check exits when it has judged the checkout
    p = mp.get_context("spawn").Process(target=kidmod.report)
    p.start()
    p.join()


if __name__ == "__main__":
    run()
"""
CHILD = """\
import sys


def report():
    print("CHILD host.server loaded:", "host.server" in sys.modules, flush=True)
"""


def test_a_spawn_child_of_the_hub_entry_does_not_load_the_hub(tmp_path: Path) -> None:
    (tmp_path / "entry.py").write_text(ENTRY)
    (tmp_path / "kidmod.py").write_text(CHILD)
    r = subprocess.run(
        [sys.executable, "-m", "entry"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=600,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    assert "CHILD host.server loaded: False" in r.stdout, (r.stdout[-600:], r.stderr[-800:])
