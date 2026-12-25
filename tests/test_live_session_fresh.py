"""#972: a test that builds a live session (`reallive.build(`) on a delivery measurement made on another timing model fails in seconds with the judge's words
(tests/built.py `fresh_delivery`), instead of waiting out its stalls (minutes: the planner refuses every motion, the drives never come on)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from source import assetsfresh
from tests import built

ROOT = Path(__file__).resolve().parent.parent
STALE = "delivery.json is stale (the timing model changed): run `uv run python -m host.session.delivery`"


def test_a_stale_delivery_fails_the_test_with_the_judges_words(monkeypatch):
    def refuse(path=None):
        raise RuntimeError(STALE)

    monkeypatch.setattr(assetsfresh, "delivery_check", refuse)
    built.delivery_refusal.cache_clear()
    try:
        with pytest.raises(pytest.fail.Exception, match=re.escape(STALE)):
            built.fresh_delivery()
    finally:
        built.delivery_refusal.cache_clear()


def test_page_contract_on_a_stale_delivery_json_fails_in_seconds_not_minutes(tmp_path):
    """The real thing, end to end: the checkout's built assets with only the delivery measurement made on another timing model, page_contract in a pytest of its own."""
    assets = built.ASSETS
    if not (assets / "delivery.json").is_file():
        pytest.fail(f"{assets}/delivery.json missing: run `npm run assets` first")
    stale = tmp_path / "assets"
    stale.mkdir()
    for entry in assets.iterdir():
        if entry.name != "delivery.json":
            (stale / entry.name).symlink_to(entry.resolve())
    (stale / "delivery.json").write_text('{"timing": {"made on": "another timing model"}, "spread": 0.0}')
    t0 = time.monotonic()
    out = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-x",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:xdist",
            "tests/test_page_contract.py::test_a_running_script_frame_matches_the_schema",
        ],
        cwd=ROOT,
        env={**os.environ, "SP2_ASSETS_DIR": str(stale)},
        capture_output=True,
        text=True,
        timeout=170,
    )
    took = time.monotonic() - t0
    assert out.returncode != 0 and "delivery.json is stale" in out.stdout, out.stdout[-1500:]
    assert took < 60, f"took {took:.0f} s: the stale delivery was not refused up front\n{out.stdout[-800:]}"
