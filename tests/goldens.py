"""Golden regressions per platform (a pytest plugin: pyproject addopts `-p tests.goldens`).

A golden is a value (a digest, a number, a list) a test compares against what an earlier run produced.
Floating-point last bits differ between machines (Accelerate vs OpenBLAS, Darwin libm vs glibc, LLVM
codegen: source/float_env.py), so goldens live under tests/goldens/<source.float_env.key()>/ and a
platform is compared with its own. A platform with none FAILS (never skips):

    record with --force-regen on this platform      # e.g. on felix: sh tools/run.sh 1 'uv run pytest --force-regen tests/test_<name>.py'

Use it for class (c) tests only: a claim that behaviour is unchanged is a same-machine A/B (compare two
runs in one process), and a correctness claim is a tolerance. Usage:

    def test_x(golden):
        golden("name", digest)      # a str, number, bool, or a JSON-able list/dict

A value that is the same bits on every platform (a numba kernel that calls no libm, on inputs built from IEEE + - * / sqrt:
tests/kernel_inputs.py) is recorded once under tests/goldens/shared/ and compared on every platform:

        golden("name", digest, shared=True)

`shared` is a claim the test makes about its own inputs and code, not a convenience: a value that reads libm, BLAS or LAPACK
differs per platform and must stay a per-platform golden, or the shared one fails on the first platform that is not where it was recorded.
"""

import json
import re
from pathlib import Path

import pytest

from source import float_env

DIR = Path(__file__).resolve().parent / "goldens"
SHARED = "shared"  # the directory of goldens that hold on every platform (golden(..., shared=True))


def pytest_addoption(parser) -> None:
    parser.addoption(
        "--force-regen",
        action="store_true",
        default=False,
        help="rewrite this platform's goldens (tests/goldens/<key>/) from what the tests produce now",
    )


def path(module: str, name: str, key: str | None = None) -> Path:
    return DIR / (key or float_env.key()) / f"{module}.{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.json"


@pytest.fixture
def golden(request):
    """golden(name, got): got equals this platform's recorded value (--force-regen records it); shared=True: the one value
    recorded for every platform (--force-regen records it only on mirrors_accelerate())."""
    module = request.module.__name__.rsplit(".", 1)[-1]
    regen = request.config.getoption("--force-regen")

    def check(name: str, got, *, shared: bool = False) -> None:
        got = json.loads(json.dumps(got))
        where = SHARED if shared else float_env.key()
        p = path(module, name, SHARED if shared else None)
        if regen:
            if shared and not float_env.mirrors_accelerate():
                pytest.fail(
                    f"a shared golden is recorded only where the kernel's numpy twin is exact ({float_env.EXACT_ACCELERATE}), not on {float_env.key()}",
                    pytrace=False,
                )
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
            return
        if not p.exists():
            pytest.fail(
                f"no golden for {where}: {p.relative_to(DIR.parent.parent)}; "
                + (
                    "record with --force-regen where the kernel's numpy twin passes (the Mac)"
                    if shared
                    else "record with --force-regen on this platform"
                ),
                pytrace=False,
            )
        assert got == json.loads(p.read_text()), f"differs from the {where} golden {p.name}"

    return check


def pytest_collection_modifyitems(items) -> None:
    """A test that asks for the `golden` fixture carries the `golden` marker: `-m golden` selects the tests that
    compare against a per-platform record, and a test cannot use the record without being counted as one."""
    for item in items:
        if "golden" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.golden)
