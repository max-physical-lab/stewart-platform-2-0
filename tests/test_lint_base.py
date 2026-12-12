"""tools/lint.sh without a BASE it can resolve fails and says why (#700): it used to take HEAD, so every changed-file gate judged nothing
and said ok."""

import os
import shutil
import subprocess
from pathlib import Path

SELECTED_BY = ("tools/lint.sh",)
LINT = Path(__file__).resolve().parent.parent / "tools" / "lint.sh"


def test_a_checkout_without_origin_main_is_refused_not_passed(tmp_path):
    (tmp_path / "tools").mkdir()
    shutil.copy(LINT, tmp_path / "tools" / "lint.sh")
    env = {k: v for k, v in os.environ.items() if k != "BASE" and not k.startswith("GIT_")}
    for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@local", "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "init"]):
        subprocess.run(["git", "-C", str(tmp_path), *args], env=env, check=True)
    r = subprocess.run(["sh", "tools/lint.sh"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "origin/main" in r.stderr and "BASE" in r.stderr, (r.returncode, r.stdout, r.stderr)
