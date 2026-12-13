"""tools/bootstrap.sh (#166): `npm run bootstrap` is the one command from a fresh clone, and it runs the three steps in order. The steps
themselves (uv, npm, the felix pull) are measured in a fresh clone, not here; this guards the entry point and its order."""

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_npm_script_runs_the_bootstrap():
    assert json.loads((ROOT / "package.json").read_text())["scripts"]["bootstrap"] == "sh tools/bootstrap.sh"


def test_the_steps_run_in_order_and_fail_closed():
    text = (ROOT / "tools" / "bootstrap.sh").read_text()
    steps = (
        "uv sync --frozen",
        "npm ci",
        "tools/assets-pull.sh local",
        "tools/products-fetch.sh",
        "tools/assets-pull.sh felix",
        "sh tools/lane.sh -m 3.5 4 npm run assets",
    )
    order = [text.index(s) for s in steps]
    assert order == sorted(order)
    assert "uv sync --frozen || {" in text and "npm ci --no-audit --no-fund || {" in text


def test_a_judge_that_crashes_stops_the_bootstrap_before_anything_is_fetched_or_built(tmp_path: Path):
    """#827: exit 2 from source.assetsfresh is a crash, not a stale product: its traceback is shown, nothing is pulled or built."""
    (tmp_path / "tools").mkdir()
    shutil.copy(ROOT / "tools" / "bootstrap.sh", tmp_path / "tools")
    for name in ("assets-pull.sh", "products-fetch.sh", "lane.sh"):
        (tmp_path / "tools" / name).write_text(f"touch {tmp_path}/ran-{name}\n")
    (tmp_path / "bin").mkdir()
    for name, body in (("uv", '[ "$1" = sync ] && exit 0\necho Traceback: boom >&2; exit 2\n'), ("npm", "exit 0\n")):
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\n{body}")
        (tmp_path / "bin" / name).chmod(0o755)
    env = os.environ | {"PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}
    r = subprocess.run(["sh", str(tmp_path / "tools" / "bootstrap.sh")], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "gave no verdict" in r.stderr and "Traceback: boom" in r.stderr, (r.stdout, r.stderr)
    assert not list(tmp_path.glob("ran-*"))
