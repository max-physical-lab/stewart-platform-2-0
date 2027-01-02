"""`.jobdesk.toml`'s here-rule against what writes products: a writer it misses is placed on another machine, and its product stays there (#724)."""

import ast
import importlib.util
import json
import os
import re
import shlex
import subprocess
import tomllib

import pytest

from core import paths
from tests.scanfacts import scan

SELECTED_BY = ("tests/test_*.py",)

_spec = importlib.util.spec_from_file_location("stages", paths.ROOT / "tools" / "stages.py")
assert _spec and _spec.loader
stages = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stages)

SCRIPTS = json.loads((paths.ROOT / "package.json").read_text())["scripts"]
DECLARED = tomllib.loads((paths.ROOT / ".jobdesk.toml").read_text())
RULES = DECLARED["rule"]
HERE = [r["match"] for r in RULES if r.get("here")]
TESTS = [f"tests/{p.name}" for p in (paths.ROOT / "tests").glob("test_*.py")]


def stays(cmd):
    return any(re.search(m, cmd) for m in HERE)


def writers():
    """Every way the steps of the pipelines that make products are typed: the step, and behind an npm script its own command and module."""
    found = set()
    todo = [
        *stages.SPACE,
        *stages.PIPELINES["assets"],
        "npm run assets",
        "npm run space",
        "npm run fw:build",
        "npm run vendor:three",
    ]
    while todo:
        cmd = todo.pop()
        found.add(cmd)
        words = shlex.split(cmd)
        if words[:2] == ["npm", "run"]:
            body = SCRIPTS[words[2]]
            found |= {m.group(0) for m in re.finditer(r"-m (?!pytest)[\w.]+(?: (?:limits|clearance|space)\b)?", body)}
    return sorted(found)


# The firmware builds as typed by hand: a flash reads .pio/build of the checkout it is run from (an old image was flashed once
# after `pio run` went to a node).
FIRMWARE = [
    "pio run -d firmware/g474 -e drg_st10",
    "platformio run -d firmware/esp32c3-link",
    "sh tools/pio.sh run -d firmware/g474",
]
FIRMWARE += ["sh tools/fw-build.sh", "cd firmware/g474 && ~/.platformio/penv/bin/pio run"]


@pytest.mark.parametrize("cmd", writers() + FIRMWARE)
def test_a_command_that_writes_products_stays_on_the_machine_that_sends_it(cmd):
    assert stays(cmd), f"{cmd!r} writes into its checkout: add it to the here-rule in .jobdesk.toml"


@pytest.mark.parametrize(
    "cmd", ["uv run python -m space space --workers 8", "uv run python -m space space out/ms.json"]
)
def test_a_search_that_writes_into_the_checkout_stays(cmd):
    assert stays(cmd)


TASKS = tomllib.loads((paths.ROOT / ".jobdesk.toml").read_text())["task"]


@pytest.mark.parametrize("name", ["assets-fresh", "tested", "heldout"])
def test_the_tasks_that_judge_this_checkouts_products_run_here(name):
    assert stays(TASKS[name]["cmd"])


@pytest.mark.parametrize(
    "cmd",
    [
        "npm run lint",
        "npm run serve",
        "npm run test",
        "uv run python -m space reach",
        "uv run python -m space.cores",
        "uv run python -m host.server",
    ]
    + [
        "sh tools/test-one.sh tests/test_delivery.py",
        "sh tools/lint.sh",
        "make -C firmware/g474 test",
        "sh tools/pio.sh --version",
    ]
    + ["uv run python -m space space /tmp/ms.json", "uv run python -m space space --workers 8 /tmp/ms.json"],
)
def test_a_command_that_only_reads_is_placed_freely(cmd):
    assert not stays(cmd)


def test_rtf_around_the_timing_tests_needs_no_bench_machine_but_a_measured_number_does():
    def needs(cmd):
        return {n for r in RULES if re.search(r["match"], cmd) for n in r.get("needs", [])}

    timing = DECLARED["task"]["timing"]["cmd"]
    assert "tools/rtf.sh" in timing and "hardware" not in needs(f"{timing} tests/test_linkio.py")
    for cmd in (
        "sh tools/rtf.sh uv run python -m evals.fidelity",
        "sh tools/rtf.sh uv run pytest -m 'not timing' tests/test_linkio.py",
    ):
        assert "hardware" in needs(cmd), cmd
    # a number measured without rtf.sh is still measured on a Mac
    for cmd in ("uv run python -m space.bench", "uv run pytest -q -m timing tests/test_linkio.py"):
        assert "darwin" in needs(cmd), cmd
    assert "darwin" not in needs("uv run pytest -q -m 'not timing' tests/test_linkio.py")


@pytest.mark.parametrize(
    ("cmd", "serves"),
    [
        ("sh deploy/deploy-felix.sh sim abc123", True),
        ("sh deploy/deploy-felix.sh --prepare-only abc123 --assets-from /x", True),
        (
            "sh deploy/deploy-felix.sh --prepare-only abc123 --build-assets",
            False,
        ),  # hours long: it would sit on the kept cores
        ("npm run lint", False),
    ],
)
def test_only_a_deploy_without_a_build_may_use_what_is_kept_for_the_bench(cmd, serves):
    assert any(r.get("serves") == "bench" for r in RULES if re.search(r["match"], cmd)) is serves


@pytest.mark.parametrize(
    ("cmd", "over"),
    [
        (
            "sh deploy/deploy-felix.sh real abc123",
            True,
        ),  # 切換：felix 不在執行池時照常經 lane 進 felix 的佇列（jobdesk `over`）
        ("uv run --frozen python -m host.client.keeper -- sh bench/x.sh", True),  # 實機的 run
        ("sh tools/fw-flash.sh firmware/g474/build/fw.bin", True),
        ("uv run python ident/camlatency.py --hub real", True),
        ("python -m host.cal.stickerfit --write /Users/test/sp2-state/board/survey", True),
        ("python -m host.cal.stickerfit --write /Users/test/sp2-state/sim/board/survey", False),
        ("python -m host.cal.stickerfit /Users/test/sp2-state/board/survey", False),
        ("sh tools/test-one.sh tests/test_fw_flash.py", False),  # 測試燒錄的程式不是燒錄
        ("uv run python -m bench.ballrun x -o /tmp/y", False),  # sp2-state 的分析取回輸入，不用逃生口
        ("sh deploy/deploy-felix.sh --prepare-only abc123", True),
        (
            "sh deploy/deploy-felix.sh --prepare-only abc123 --build-assets",
            False,
        ),  # 在 felix 上建置是重運算：它等 felix 回到池裡
        ("sh deploy/deploy-felix.sh --build-assets abc123", False),
        ("npm run lint", False),
    ],
)
def test_what_acts_on_felix_by_nature_goes_there_out_of_the_pool_but_a_build_or_an_analysis_does_not(cmd, over):
    assert any(r.get("over") == "felix" for r in RULES if re.search(r["match"], cmd)) is over


@pytest.mark.parametrize(
    ("cmd", "reads"),
    [
        (TASKS["lint"]["cmd"], False),
        ("npm run lint", False),
        (TASKS["fw-test"]["cmd"], False),
        (TASKS["rust-test"]["cmd"], False),
        (TASKS["rust-lint"]["cmd"], False),
        # #1432: a deploy step works in a worktree and a cache of its own and judges those products. The submitting checkout's are never
        # read, yet judging them printed that checkout's stale lines in the prepare's output as if they were the deployed set's.
        (f"{TASKS['deploy-prepare']['cmd']} 3183fba7f648c7a8b3b632bb59043eeaae1bd670", False),
        (f"{TASKS['deploy-build']['cmd']} 3183fba7f648c7a8b3b632bb59043eeaae1bd670", False),
        (f"{TASKS['asset-full']['cmd']} 3183fba7f648c7a8b3b632bb59043eeaae1bd670", False),
        (f"{TASKS['deploy']['cmd']} sim 3183fba7f648c7a8b3b632bb59043eeaae1bd670", False),
    ]
    + [
        (f"{TASKS['deploy-prepare']['cmd']} 3183fba7f648 && sh tools/test-one.sh tests/test_delivery.py", True),
        # jobdesk runs `sh -c '<string>'`: a second command rides in through a substitution, a backtick or a newline as well as `&&`, `;` and `|`
        # #1462: the cargo alternative of the lint rule
        (f"{TASKS['rust-test']['cmd']} $(sh tools/test-one.sh tests/test_delivery.py)", True),
        ("cargo clippy `sh tools/test-one.sh tests/test_delivery.py`", True),
        (f"{TASKS['rust-test']['cmd']}\nsh tools/test-one.sh tests/test_delivery.py", True),
        (f"{TASKS['deploy-build']['cmd']} $(sh tools/test-one.sh tests/test_delivery.py)", True),
        (f"{TASKS['deploy-build']['cmd']} `sh tools/test-one.sh tests/test_delivery.py`", True),
        (f"{TASKS['deploy-prepare']['cmd']} 3183fba7f648\nsh tools/test-one.sh tests/test_delivery.py", True),
        (f"{TASKS['deploy-prepare']['cmd']} 3183fba7f648; sh tools/test-one.sh tests/test_delivery.py", True),
        (f"{TASKS['deploy-prepare']['cmd']} 3183fba7f648 | sh tools/test-one.sh tests/test_delivery.py", True),
        # a deploy step at the end of a chain: the rule is anchored at its start
        (f"sh tools/test-one.sh tests/test_delivery.py && {TASKS['deploy-build']['cmd']} 3183fba7f648", True),
        ("sh tools/lint.sh && sh tools/test-one.sh tests/test_delivery.py", True),
        # the --all sweep spellings read no built product either (lint.sh accepts --all; package.json's lint:all)
        ("sh tools/lint.sh --all", False),
        ("npm run lint:all", False),
        ("sh tools/lint.sh --all && sh tools/test-one.sh tests/test_delivery.py", True),
        (f"{TASKS['rust-test']['cmd']} && sh tools/test-one.sh tests/test_delivery.py", True),
        ("sh tools/test-one.sh tests/test_delivery.py", True),
    ],
)
def test_only_a_command_that_reads_no_built_product_says_so(cmd, reads):
    assert any(r.get("assets") is False and re.search(r["match"], cmd) for r in RULES) is not reads


def sent_to_a_mac():
    """The test files whose run a rule sends to a Mac."""
    darwin = [r["match"] for r in RULES if "darwin" in r.get("needs", [])]
    return [n for n in TESTS if any(re.search(m, f"sh tools/test-one.sh {n}") for m in darwin)]


@pytest.mark.parametrize(
    "path", ["tests/test_lane_place.py", "tests/test_deploy_scripts.py", "tests/test_thread_qos.py"]
)
def test_a_test_of_what_only_a_mac_does_runs_on_a_mac(path):
    assert any("darwin" in r.get("needs", []) for r in RULES if re.search(r["match"], f"sh tools/test-one.sh {path}"))


def _needs_macos(rel: str, tree: ast.Module) -> bool:
    """Whether a test module says that a case of it needs macOS: in an `allowed(premise=…)` that names it, or by `needs_host("macos")`."""
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    said = [k.value for n in calls for k in n.keywords if k.arg == "premise"]
    said += [n.args[0] for n in calls if isinstance(n.func, ast.Attribute) and n.func.attr == "needs_host" and n.args]
    return any(re.search("macos|darwin", ast.unparse(v), re.IGNORECASE) for v in said)


def test_every_test_file_that_says_it_needs_macos_runs_on_a_mac():
    """#2032: on a Linux node such a case is skipped, and the task counts as passed."""
    needs = {n for n, macos in scan(__file__, TESTS, _needs_macos).items() if macos}
    missing = sorted(needs - set(sent_to_a_mac()))
    assert needs and not missing, f"add to the Mac rule and to [task.ci-mac] in .jobdesk.toml: {missing}"


def _needs_saved_frames(rel: str, tree: ast.Module) -> bool:
    """Whether a test module reads frames kept outside the repo: a premise that says so, or a path under sp2-state/fixtures."""
    if rel.endswith("test_jobdesk_rules.py"):  # this file names the phrases only to detect them
        return False
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    said = [k.value for n in calls for k in n.keywords if k.arg == "premise"]
    said += [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    texts = [ast.unparse(v) for v in said]
    return any("kept outside the repo" in t.lower() or "sp2-state/fixtures" in t for t in texts)


def test_every_test_file_that_needs_saved_frames_runs_on_a_mac():
    """#2036/#2097: on a cloud machine the saved frames are absent, the case skips, and the task counts as passed."""
    needs = {n for n, saved in scan(__file__, TESTS, _needs_saved_frames).items() if saved}
    missing = sorted(needs - set(sent_to_a_mac()))
    assert needs and not missing, f"add to the Mac rule and to [task.ci-mac] in .jobdesk.toml: {missing}"


@pytest.mark.parametrize(
    "cmd",
    [
        "uv run python -m bench.ballrun /private/tmp/x/real.tape.mcap -o /tmp/charts",
        "uv run python fit.py --runs /Users/chenliangyu/sp2-state/runs",
        "env KIT=/private/tmp/x/recordings uv run python fit.py",
        "uv run python fit.py /private/tmp/x/recordings/rests.npz",
    ],
)
def test_a_command_that_names_recordings_of_the_real_machine_never_goes_to_a_cloud_machine(cmd):
    """A cloud machine is not ours; the files a command names go with it (12-25: derived recordings were copied to one)."""
    assert any("darwin" in r.get("needs", []) for r in RULES if re.search(r["match"], cmd))


@pytest.mark.parametrize(
    ("cmd", "size"),
    [("npm run assets", (2, 3)), ("uv run python tools/stages.py run space", (4, 0)), ("npm run lint", (0, 0))],
)
def test_a_product_build_is_never_sized_by_one_core_of_history(cmd, size):
    hit = [r for r in RULES if re.search(r["match"], cmd)]
    assert tuple(max((r.get(k, 0) for r in hit), default=0) for k in ("cpu", "gb")) == size


def test_the_nightly_mac_job_runs_every_test_file_only_a_mac_can_judge():
    mac_job = (paths.ROOT / ".github" / "workflows" / "tests.yml").read_text().split("\n  mac:\n")[1]
    assert '\n          rc=0; "$HOME/.local/bin/jobdesk" ci-mac || rc=$?\n' in mac_job, (
        "submit through jobdesk so a closed executor refuses immediately"
    )
    command = TASKS["ci-mac"]["cmd"]
    assert stays(command), "keep the JUnit report in the workflow checkout"
    only_mac = sent_to_a_mac()
    assert only_mac and [n for n in only_mac if n not in shlex.split(command)] == []


@pytest.mark.parametrize("name", ["deploy-build", "deploy-prepare", "deploy"])
def test_a_deploy_step_runs_the_script_of_the_commit_it_names(name):
    """jobdesk#120: run from the submitting checkout, a deploy ran its copy of the script (the shared checkout was 151 commits behind) and a step
    the sha added was skipped with rc 0; the commit it names is where it runs."""
    assert TASKS[name].get("sha") is True


def _mac_step() -> str:
    """The Mac job's test step as the shell script the runner runs (its `run: |` block, dedented)."""
    mac_job = (paths.ROOT / ".github" / "workflows" / "tests.yml").read_text().split("\n  mac:\n")[1]
    step = next(s for s in mac_job.split("\n      - ") if '"$HOME/.local/bin/jobdesk" ci-mac' in s)
    return "\n".join(line[10:] for line in step.split("run: |\n", 1)[1].splitlines()) + "\n"


REFUSED = 'echo "jobdesk: this Mac is out of the executor pool (bench work): submit from another Mac" >&2; exit 1'


@pytest.mark.parametrize(
    ("fresh", "jobdesk", "rc", "missing"),
    [
        (
            "1",
            "mkdir -p test-results && echo '<testsuite/>' > test-results/junit.xml; exit 0",
            0,
            False,
        ),  # in the pool: passed
        (
            "1",
            "mkdir -p test-results && echo '<testsuite/>' > test-results/junit.xml; exit 1",
            1,
            False,
        ),  # a failed test
        ("1", REFUSED, 1, True),  # out of the pool: refused at submission, so pytest never ran
        ("0", "exit 0", 1, True),  # no products verified fresh for the commit: not submitted
    ],
)
def test_the_mac_step_tells_missing_coverage_from_a_failed_test(tmp_path, fresh, jobdesk, rc, missing):
    """#1852, run as the runner runs it, in both pool states: a report is a verdict and its status stands; no report (the submission refused,
    or not made for want of fresh products) fails as missing coverage, with the cover from an oscar checkout."""
    stub = tmp_path / "home" / ".local" / "bin" / "jobdesk"
    stub.parent.mkdir(parents=True)
    stub.write_text(f"#!/bin/sh\necho called >> {tmp_path}/called\n{jobdesk}\n")
    stub.chmod(0o755)
    checkout = tmp_path / "checkout"
    (checkout / "test-results").mkdir(parents=True)
    (checkout / "test-results" / "junit.xml").write_text(
        "<testsuite/>"
    )  # an earlier run's report must not stand for this one
    env = os.environ | {"HOME": str(tmp_path / "home"), "FRESH": fresh, "GITHUB_SHA": "a" * 40}
    r = subprocess.run(
        ["bash", "-e", "-c", _mac_step()], cwd=checkout, env=env, capture_output=True, text=True, timeout=60
    )
    assert r.returncode == rc, (r.stdout, r.stderr)
    assert ("::error title=Mac-only coverage missing (not a test failure)::" in r.stdout) is missing, r.stdout
    assert ("jobdesk ci-mac" in r.stdout) is missing  # the cover is named only for missing coverage
    assert (tmp_path / "called").exists() is (fresh == "1")
