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


def test_a_run_of_many_keys_bounds_each_for_multi_key_commands_only_never_for_a_single_tool_job():
    """r5: `npm run assets && python -m design.run` learned a bound of 1.76 GB for BOTH keys; a job of the one tool alone was then charged it."""
    cm.learn("SP2_WORKERS=24 npm run assets && uv run python -m design.run web/x", "@@SP2 peak_gb=42 p=24\n")  # 1.75 a process
    assert cm.describe("uv run python -m design.run web/x") == (cm.DEFAULT, "default")  # one key: the bound does not apply
    assert cm.describe("npm run assets") == (cm.DEFAULT, "default")
    gb, kind = cm.describe("npm run assets && python -m design.run --other")  # the same key set in another form: measured as a set
    assert (round(gb, 3), kind) == (round(1.75 * 1.15, 3), "measured")
    cm.learn("npm run study && python -m design.run", "@@SP2 peak_gb=3 p=1\n")  # another pair, sharing design.run
    gb, kind = cm.describe("npm run assets && npm run study && python -m design.run")  # a third combination: each key's bound, the largest
    assert (round(gb, 3), kind) == (round(3 * 1.15, 3), "bound")


def test_a_gate_over_many_files_bounds_each_file_but_an_exact_run_of_a_file_overrides():
    cm.learn("pytest tests/test_a.py tests/test_b.py", "@@SP2 peak_gb=8 p=2\n")
    assert cm.estimate("pytest tests/test_a.py tests/test_b.py tests/test_c.py") == pytest.approx(4 * 1.15)  # a bound among a gate's files
    cm.learn("pytest tests/test_a.py", "@@SP2 peak_gb=1 p=1\n")
    assert cm.describe("pytest tests/test_a.py") == (pytest.approx(1.15), "measured")  # a run of this file alone: exact


@pytest.mark.parametrize(("cmd", "keys"), [
    ("uv run python -m returning.bench -n 4 --sensor today --workers 30", ["-m returning.bench"]),
    ("python3.13 -X dev -m space.audit web/assets", ["-m space.audit"]),
    ("uv run --no-project python -m timeit -n 1", ["-m timeit"]),
    ("npm run assets", ["npm run assets"]),
    ("npm run --silent battery -- --fast", ["npm run battery"]),
    ("SP2_WORKERS=24 npm run assets && mkdir -p d && uv run python -m space.audit web/x 2>&1 | tee l", ["-m space.audit", "npm run assets"]),
    ("sh -c 'cd x && uv run python -m returning.bench -n 4; npm run study'", ["-m returning.bench", "npm run study"]),
    ("bash -c \"uv run pytest -q tests/test_host_live.py\"", ["tests/test_host_live.py"]),
    ("echo -m not-python; ls", []),
])
def test_the_keys_of_the_command_forms_a_queue_holds(cmd, keys):
    assert cm.keys(cmd) == keys


def test_a_learned_figure_is_found_again_through_every_form_of_the_same_tool():
    cm.learn("uv run python -m returning.bench -n 4 --sensor today --workers 30", "@@SP2 peak_gb=24 p=30\n")  # 0.8 a process
    for cmd in ("uv run python -m returning.bench -n 4 --sensor oracle --workers 30", "sh -c 'uv run python -m returning.bench --x'", "python -m returning.bench"):
        assert cm.describe(cmd) == (pytest.approx(0.8 * 1.15), "measured"), cmd


def test_est_many_answers_a_line_per_command():
    import io  # noqa: PLC0415
    import sys  # noqa: PLC0415
    cm.learn("python -m returning.bench", "@@SP2 peak_gb=8 p=10\n")
    out = io.StringIO()
    old_in, old_out = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = io.StringIO("python -m returning.bench\necho nothing\n"), out
    try:
        assert cm.main(["x", "est-many"]) == 0
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    assert out.getvalue().splitlines() == ["0.92\tmeasured", "2.00\tdefault"]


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
