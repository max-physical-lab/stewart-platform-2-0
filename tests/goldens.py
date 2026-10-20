"""Golden regressions per platform (a pytest plugin: pyproject addopts `-p tests.goldens`).

A golden is a value (a digest, a number, a list) a test compares against what an earlier run produced.
Floating-point last bits differ between machines (Accelerate vs OpenBLAS, Darwin libm vs glibc, LLVM
codegen: source/platform.py), so goldens live under tests/goldens/<source.platform.key()>/ and a
platform is compared with its own. A platform with none FAILS (never skips):

    record with --force-regen on this platform      # e.g. on the AWS box: tools/cloud-run.sh @work 'uv run pytest --force-regen tests/test_x.py' tests/goldens

Use it for class (c) tests only: a claim that behaviour is unchanged is a same-machine A/B (compare two
runs in one process), and a correctness claim is a tolerance. Usage:

    def test_x(golden):
        golden("name", digest)      # a str, number, bool, or a JSON-able list/dict
"""

import json
import re
from pathlib import Path

import pytest

from source import platform as float_env

DIR = Path(__file__).resolve().parent / "goldens"


def pytest_addoption(parser) -> None:
    parser.addoption("--force-regen", action="store_true", default=False,
                     help="rewrite this platform's goldens (tests/goldens/<key>/) from what the tests produce now")


def path(module: str, name: str, key: str | None = None) -> Path:
    return DIR / (key or float_env.key()) / f"{module}.{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.json"


@pytest.fixture
def golden(request):
    """golden(name, got): got equals this platform's recorded value (--force-regen records it)."""
    module = request.module.__name__.rsplit(".", 1)[-1]
    regen = request.config.getoption("--force-regen")

    def check(name: str, got) -> None:
        got = json.loads(json.dumps(got))
        p = path(module, name)
        if regen:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
            return
        if not p.exists():
            pytest.fail(f"no golden for {float_env.key()}: {p.relative_to(DIR.parent.parent)}; "
                        "record with --force-regen on this platform", pytrace=False)
        assert got == json.loads(p.read_text()), f"differs from the {float_env.key()} golden {p.name}"

    return check


def pytest_collection_modifyitems(items) -> None:
    """A test that asks for the `golden` fixture carries the `golden` marker: `-m golden` selects the tests that
    compare against a per-platform record, and a test cannot use the record without being counted as one."""
    for item in items:
        if "golden" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.golden)
