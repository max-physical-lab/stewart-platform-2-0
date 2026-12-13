"""tools/bootstrap.sh (#166): `npm run bootstrap` is the one command from a fresh clone, and it runs the three steps in order. The steps
themselves (uv, npm, the felix pull) are measured in a fresh clone, not here; this guards the entry point and its order."""

import json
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
