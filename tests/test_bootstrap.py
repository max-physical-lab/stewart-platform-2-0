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
        "jobdesk deploy-build",
    )
    order = [text.index(s) for s in steps]
    assert order == sorted(order)
    assert "uv sync --frozen || {" in text and "npm ci --no-audit --no-fund || {" in text


def bootstrap(tmp_path: Path, judge: str, board: str = "") -> subprocess.CompletedProcess[str]:
    """The script alone in tmp_path: its tools only leave a mark that they ran, `uv run` is `judge`, `jobdesk board` prints `board`."""
    (tmp_path / "tools").mkdir()
    shutil.copy(ROOT / "tools" / "bootstrap.sh", tmp_path / "tools")
    for name in ("assets-pull.sh", "products-fetch.sh", "lane.sh"):
        (tmp_path / "tools" / name).write_text(f"touch {tmp_path}/ran-{name}\n")
    (tmp_path / "bin").mkdir()
    (tmp_path / "board").write_text(board)
    bodies = (
        ("uv", f'[ "$1" = sync ] && exit 0\n{judge}\n'),
        ("npm", "exit 0\n"),
        ("jobdesk", f"cat {tmp_path}/board\n"),
    )
    for name, body in bodies:
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\n{body}")
        (tmp_path / "bin" / name).chmod(0o755)
    env = os.environ | {"PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}
    env["SP2_JOBDESK"] = str(tmp_path / "bin" / "jobdesk")
    return subprocess.run(
        ["sh", str(tmp_path / "tools" / "bootstrap.sh")], env=env, capture_output=True, text=True, timeout=60
    )


def test_a_judge_that_crashes_stops_the_bootstrap_before_anything_is_fetched_or_built(tmp_path: Path):
    """#827: exit 2 from assets.assetsfresh is a crash, not a stale product: its traceback is shown, nothing is pulled or built."""
    r = bootstrap(tmp_path, "echo Traceback: boom >&2; exit 2")
    assert r.returncode == 1 and "gave no verdict" in r.stderr and "Traceback: boom" in r.stderr, (r.stdout, r.stderr)
    assert not list(tmp_path.glob("ran-*"))


def test_with_no_fresh_set_anywhere_bootstrap_stops_and_builds_nothing(tmp_path: Path):
    """#891: it names deploy-build and the build already queued, and never starts a build of its own."""
    queued = "14390 Running    23m/1.5h 4.0c 4.0G >felix [50f58db9] deploy-prepare 868dbb178 --build-assets\n"
    r = bootstrap(
        tmp_path,
        "echo motion_space.json is stale >&2; exit 1",
        queued + "14014 Running 40m/28m [50f58db9] test tests/test_ident_servo.py\n",
    )
    assert r.returncode == 1 and "bootstrap: ready" not in r.stdout, (r.stdout, r.stderr)
    assert "motion_space.json is stale" in r.stderr and "jobdesk deploy-build" in r.stderr, r.stderr
    assert "14390" in r.stderr and "14014" not in r.stderr, r.stderr
    assert sorted(p.name for p in tmp_path.glob("ran-*")) == ["ran-assets-pull.sh", "ran-products-fetch.sh"]
