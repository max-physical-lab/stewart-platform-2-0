"""tools/node-test.sh in a checkout without node_modules: a failed run says which command makes them (#779)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SELECTED_BY = ("tools/node-test.sh",)
SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "node-test.sh"


@pytest.mark.parametrize("rc, modules, hinted", [(1, False, True), (1, True, False), (0, False, False)])
def test_a_failed_run_without_node_modules_names_the_command(tmp_path, rc, modules, hinted):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests").mkdir()
    shutil.copy(SCRIPT, tmp_path / "tools" / "node-test.sh")
    if modules:
        (tmp_path / "node_modules").mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool, body in (("uv", "echo /x/resolver.mjs"), ("node", f"exit {rc}")):
        (bin_dir / tool).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / tool).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(
        ["sh", "tools/node-test.sh", "tests/a.test.mjs"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == rc and ("npm run bootstrap" in done.stderr) is hinted, done.stderr
