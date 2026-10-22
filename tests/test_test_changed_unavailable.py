"""tools/test-changed.sh never moves the non-timing pytest files onto this laptop because a cloud run did not happen (a failed ship, a dropped
link, AWS not answering, a spent budget): 927 tests once ran locally for 7 minutes after a failed upload. The only local fallbacks are no cloud
key at all (at most SP2_LOCAL_MAX_FILES = 20 files) and an explicit SP2_LOCAL=1. Scratch git repo with stub tools, uv and node; the stub uv
records every local pytest run in local-pytest.log."""

import subprocess
from pathlib import Path

from tests.stubrepo import SCRIPT, stub_repo

SHIP_CAUSE = "ssh: connect to host 3.4.5.6 port 22: Operation timed out"


def _run(tmp: Path, *, files: int = 3, available: int = 0, cloud_tag: str = "", cloud_msg: str = "", cloud_exit: int = 69,
         args: tuple[str, ...] = (), env_extra: dict[str, str] | None = None):
    names = [f"tests/test_{i}.py" for i in range(files)]
    env = stub_repo(tmp, f'#!/bin/sh\ncase "$*" in *"--why"*) printf "%s\\n" {" ".join(names)} ;; *"--heavy"*) exit 1 ;;\n'
                    f'*"run pytest"*) echo "$*" >> "{tmp}/local-pytest.log" ;; esac\nexit 0\n', env_extra)
    for n in names:
        (tmp / n).write_text("def test_x():\n    pass\n")
    (tmp / "tools" / "test-gb.txt").write_text("")
    (tmp / "tools" / "lane-remote.sh").write_text(f'[ "$1" = --available ] && exit {available}\nexit 0\n')
    tag = f"echo '@@SP2 unavailable={cloud_tag}' >&2\n" if cloud_tag else ""
    (tmp / "tools" / "cloud-run.sh").write_text(f"echo \"$@\" > '{tmp}/cloud-called'\necho '{cloud_msg}' >&2\n{tag}exit {cloud_exit}\n")
    (tmp / "tools" / "lane.sh").write_text('shift "$#" 2>/dev/null; exec "$@"\n')
    return subprocess.run(["sh", str(SCRIPT), *args], cwd=tmp, env=env, capture_output=True, text=True, timeout=60)


def _local(tmp: Path) -> bool:
    return (tmp / "local-pytest.log").exists()


def test_a_ship_failure_fails_with_cloud_ships_own_cause_and_never_runs_locally(tmp_path):
    r = _run(tmp_path, files=30, cloud_tag="ship", cloud_msg=f"cloud-run: shipping to the box failed: {SHIP_CAUSE}", args=("--remote",))
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert not _local(tmp_path)
    assert SHIP_CAUSE in r.stderr  # the cause is in the tail, not only in a log nobody opens
    assert "NOT run on this laptop" in r.stderr and "(ship)" in r.stderr
    assert "SP2_LOCAL=1 npm run test:changed" in r.stderr  # and how to run them here on purpose


def test_a_ship_failure_with_few_files_does_not_run_locally_either(tmp_path):
    r = _run(tmp_path, files=2, cloud_tag="ship", cloud_msg="cloud-run: shipping to the box failed", args=("--remote",))
    assert r.returncode == 1 and not _local(tmp_path), (r.stdout, r.stderr)


def test_aws_not_answering_or_a_box_that_will_not_boot_is_not_a_reason_to_run_locally(tmp_path):
    for tag in ("box", "budget"):
        d = tmp_path / tag
        d.mkdir()
        r = _run(d, files=5, cloud_tag=tag, cloud_msg=f"cloud-run: {tag} trouble", args=("--remote",))
        assert r.returncode == 1 and not _local(d), (tag, r.stdout, r.stderr)
        assert f"({tag})" in r.stderr


def test_an_untagged_exit_69_is_unknown_and_refused_like_the_rest(tmp_path):
    r = _run(tmp_path, files=2, cloud_msg="something odd", args=("--remote",))
    assert r.returncode == 1 and not _local(tmp_path), (r.stdout, r.stderr)
    assert "(unknown)" in r.stderr


def test_no_cloud_key_runs_a_few_files_here(tmp_path):
    r = _run(tmp_path, files=5, cloud_tag="nokey", cloud_msg="cloud-run: no key", args=("--remote",))
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _local(tmp_path) and "not slow and not timing" in (tmp_path / "local-pytest.log").read_text()


def test_no_cloud_key_with_a_pile_of_files_refuses_and_prints_the_command(tmp_path):
    r = _run(tmp_path, files=25, cloud_tag="nokey", cloud_msg="cloud-run: no key", args=("--remote",))
    assert r.returncode == 1 and not _local(tmp_path), (r.stdout, r.stderr)
    assert "SP2_LOCAL=1 npm run test:changed" in r.stderr


def test_the_local_cap_is_adjustable(tmp_path):
    r = _run(tmp_path, files=25, cloud_tag="nokey", cloud_msg="cloud-run: no key", args=("--remote",), env_extra={"SP2_LOCAL_MAX_FILES": "40"})
    assert r.returncode == 0 and _local(tmp_path), (r.stdout, r.stderr)


def test_a_spent_budget_refuses_up_front_without_calling_the_cloud_or_running_locally(tmp_path):
    r = _run(tmp_path, files=4, available=3, env_extra={"SP2_CLOUD": "1"})
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert not _local(tmp_path) and not (tmp_path / "cloud-called").exists()
    assert "budget is spent" in r.stderr and "SP2_LOCAL=1 npm run test:changed" in r.stderr


def test_no_key_at_all_without_the_flag_runs_few_files_here_and_refuses_a_pile(tmp_path):
    few = tmp_path / "few"
    few.mkdir()
    r = _run(few, files=4, available=2, env_extra={"SP2_CLOUD": "1"})
    assert r.returncode == 0 and _local(few) and not (few / "cloud-called").exists(), (r.stdout, r.stderr)
    pile = tmp_path / "pile"
    pile.mkdir()
    r = _run(pile, files=30, available=2, env_extra={"SP2_CLOUD": "1"})
    assert r.returncode == 1 and not _local(pile), (r.stdout, r.stderr)
    assert "no cloud key" in r.stderr and "SP2_LOCAL=1 npm run test:changed" in r.stderr


def test_the_cloud_is_not_asked_unless_opted_in(tmp_path):
    """No --remote and no SP2_CLOUD (user, 2026-10-23): everything runs here in the lane, however many files, and the cloud is not even asked."""
    r = _run(tmp_path, files=30, available=0)
    assert r.returncode == 0 and _local(tmp_path) and not (tmp_path / "cloud-called").exists(), (r.stdout, r.stderr)


def test_an_explicit_sp2_local_runs_everything_here_whatever_the_count(tmp_path):
    r = _run(tmp_path, files=30, available=3, env_extra={"SP2_LOCAL": "1"})
    assert r.returncode == 0 and _local(tmp_path) and not (tmp_path / "cloud-called").exists(), (r.stdout, r.stderr)
    d = tmp_path / "flag"
    d.mkdir()
    r = _run(d, files=30, available=3, args=("--local",))
    assert r.returncode == 0 and _local(d), (r.stdout, r.stderr)


def test_the_gate_goes_to_the_box_as_a_gate_with_lane_priority_zero(tmp_path):
    """Gate jobs must not queue behind the batch's jobs for the box's memory (their workers once died of it)."""
    r = _run(tmp_path, files=3, cloud_exit=0, args=("--remote",))
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "--lane-prio 0" in (tmp_path / "cloud-called").read_text()
