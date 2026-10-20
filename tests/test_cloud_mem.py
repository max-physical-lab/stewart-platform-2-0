"""tools/cloud_mem.py: GB per process of a cloud job, from the seed table and the peaks earlier runs measured."""

import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("cloud_mem", Path(__file__).resolve().parent.parent / "tools" / "cloud_mem.py")
assert SPEC and SPEC.loader
cm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cm)


@pytest.fixture(autouse=True)
def tables(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "SEED", tmp_path / "seed.tsv")
    monkeypatch.setattr(cm, "LEARNED", tmp_path / "learned.tsv")
    (tmp_path / "seed.tsv").write_text("# key GB\ntests/test_known.py 2.6\ntests/test_small.py 0.8\n-m space.audit 3.1\n")


def test_keys_are_the_test_files_the_module_and_the_npm_script():
    cmd = "uv run pytest -q tests/test_a.py tests/test_b.py -n 4; uv run python -m space.audit --x; npm run battery"
    assert cm.keys(cmd) == ["tests/test_a.py", "tests/test_b.py", "-m space.audit", "npm run battery"]


def test_the_estimate_is_the_largest_over_the_keys_and_unknown_ones_are_charged_the_default():
    assert cm.estimate("pytest tests/test_known.py") == 2.6
    assert cm.estimate("python -m space.audit") == 3.1
    assert cm.estimate("pytest tests/test_small.py tests/test_unknown.py") == cm.DEFAULT == 2.0  # the unknown file may be the heavy one
    assert cm.estimate("echo hi") == 2.0


def test_a_measured_peak_is_per_process_with_a_margin_and_raises_a_known_key():
    log = "lots of output\n@@SP2 peak_gb=18.00 p=4\n"
    assert cm.learn("pytest tests/test_known.py", log) == 4.5
    assert cm.estimate("pytest tests/test_known.py") == pytest.approx(4.5 * 1.15)  # above the seed's 2.6: the seed was too low
    assert cm.learn("pytest tests/test_light.py", "@@SP2 peak_gb=0.60 p=1\n") == 0.6
    assert cm.estimate("pytest tests/test_light.py") == pytest.approx(0.69)  # below the default: measured, so trusted


def test_only_the_last_few_runs_count_so_a_lighter_branch_is_noticed():
    for gb in (9, 1, 1, 1, 1, 1):
        cm.learn("pytest tests/test_x.py", f"@@SP2 peak_gb={gb} p=1\n")
    assert cm.estimate("pytest tests/test_x.py") == pytest.approx(1.15)  # the 9 GB run left the window of 5


def test_a_run_of_many_files_only_bounds_each_and_an_exact_run_overrides_the_bound():
    cm.learn("pytest tests/test_a.py tests/test_b.py", "@@SP2 peak_gb=8 p=2\n")
    assert cm.estimate("pytest tests/test_a.py") == pytest.approx(4 * 1.15)  # a bound: all that is known
    cm.learn("pytest tests/test_a.py", "@@SP2 peak_gb=1 p=1\n")
    assert cm.estimate("pytest tests/test_a.py") == pytest.approx(1.15)  # a run of this file alone: exact
    assert cm.estimate("pytest tests/test_b.py") == pytest.approx(4 * 1.15)


def test_keys_with_a_space_survive_the_next_rewrite():
    """`-m timeit` and `npm run x` hold a space: the learned file is tab-separated, or the next run (of another job) would drop them. Found in
    the real e2e: the first batch's learned peak vanished when the next job's log was learned."""
    cm.learn("python3 -m timeit -n 1", "@@SP2 peak_gb=0.42 p=1\n")
    cm.learn("echo no key", "@@SP2 peak_gb=0.10 p=1\n")  # rewrites the file
    cm.learn("npm run battery", "@@SP2 peak_gb=2 p=1\n")
    assert cm.estimate("python3 -m timeit") == pytest.approx(0.42 * 1.15)
    assert cm.estimate("npm run battery") == pytest.approx(2 * 1.15)


def test_a_log_without_a_peak_teaches_nothing():
    assert cm.learn("pytest tests/test_a.py", "output only\n") is None
    assert not cm.LEARNED.exists()
