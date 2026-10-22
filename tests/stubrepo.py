"""The scratch git repo with stub bin/ tools (uv, node) that tools/test-changed.sh runs in, shared by its tests."""

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "test-changed.sh"


def stub_repo(tmp: Path, uv: str, env_extra: dict[str, str] | None = None) -> dict[str, str]:
    """tmp becomes a git repo with tools/, tests/ and bin/ (stub uv and node); returns the env to run the script in."""
    (tmp / "tools").mkdir()
    (tmp / "tests").mkdir()
    (tmp / "bin").mkdir()
    (tmp / "bin" / "uv").write_text(uv)
    (tmp / "bin" / "node").write_text("#!/bin/sh\nexit 0\n")
    for f in (tmp / "bin").iterdir():
        f.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {"PATH": f"{tmp / 'bin'}:{os.environ['PATH']}"}
    subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
    return env | (env_extra or {})
