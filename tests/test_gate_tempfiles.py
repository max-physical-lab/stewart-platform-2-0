"""The strict gates write a temp config into the repo root while they run (pyright and tsc take the config's dir as the project root).

An untracked file there shows in `git status` and races `tools/run.sh`'s snapshot (`git add -A` stats it after it is gone), so every
name a gate writes must be gitignored. The names come from the gates' own source, so a renamed prefix is caught here too.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATES = ("tools/strict_gate.py", "tools/strict_gate_js.py")


def _written_names() -> list[str]:
    names = []
    for gate in GATES:
        text = (ROOT / gate).read_text(encoding="utf-8")
        m = re.search(r'prefix="([^"]+)", suffix="([^"]+)"', text)
        assert m, f"{gate}: no NamedTemporaryFile prefix/suffix found"
        names.append(f"{m.group(1)}abc12345{m.group(2)}")
    return names


def test_strict_gate_temp_configs_are_gitignored() -> None:
    names = _written_names()
    out = subprocess.run(["git", "check-ignore", *names], cwd=ROOT, capture_output=True, text=True, check=False)
    ignored = set(out.stdout.split())
    missing = [n for n in names if n not in ignored]
    assert not missing, f"the strict gates write these into the repo root, and they are not gitignored: {missing}"
