"""tools/assets-pull.sh local (#797): this Mac's own copies (kept sets, other checkouts, deployed builds) are judged and the first fresh one
is taken, with no ssh; a judge that crashes is an error, not a stale copy (#827). The sandbox is the lane Box, as in tests/test_assets_pull.py."""

import shutil
import subprocess

from tests.assets_pull_box import pull, staged
from tests.lane_box import Box, is_stale, mark_stale


def test_local_takes_a_fresh_set_this_mac_keeps_with_no_ssh(tmp_path):
    """`local` (#797): a kept set the judge accepts replaces stale products, a refused one is passed over, and no other Mac is asked."""
    b = Box(tmp_path)
    mark_stale(b)
    env = {"HOME": str(tmp_path / "home"), "SP2_PRODUCT_CACHE": str(tmp_path / "cache")}  # no deploys and no sets but the test's

    def keep(name: str, space: str) -> None:
        entry = tmp_path / "cache" / "sets" / name
        (entry / "web" / "assets").mkdir(parents=True)
        (entry / "web" / "assets" / "motion_space.json").write_text(space)
        (entry / ".whole").touch()

    keep("old-code", "STALE\n")
    none = pull(b, source="local", **env)
    assert none.returncode == 1 and is_stale(b), (none.stdout, none.stderr)
    keep("this-code", "kept\n")
    took = pull(b, source="local", **env)
    assert took.returncode == 0 and (b.repo / "web" / "assets" / "motion_space.json").read_text() == "kept\n", (took.stdout, took.stderr)
    assert not (tmp_path / "ssh-calls").exists()


def test_local_passes_over_a_source_that_is_gone(tmp_path):
    """Another run's temporary worktree, listed as a source and removed before the copy, ended a deploy-build with exit 73 (12-14)."""
    b = Box(tmp_path)
    mark_stale(b)
    gone = tmp_path / "gone"
    subprocess.run(["git", "-C", str(b.repo), "worktree", "add", "-q", "--detach", str(gone)], check=True, env=b.env)
    shutil.rmtree(gone)  # git still lists it
    r = pull(b, source="local", HOME=str(tmp_path / "home"), SP2_PRODUCT_CACHE=str(tmp_path / "cache"))
    assert r.returncode == 1 and "not judged" not in r.stderr and is_stale(b) and staged(b) == [], (r.stdout, r.stderr)


def test_local_says_a_crashing_judge_instead_of_calling_every_copy_stale(tmp_path):
    """#827: with no verdict on any source the judge is what is broken (exit 73, its message shown); one crashing source among judged ones
    is said and passed over; a refusal's reason is not swallowed."""
    b = Box(tmp_path)
    mark_stale(b)
    env = {"HOME": str(tmp_path / "home"), "SP2_PRODUCT_CACHE": str(tmp_path / "cache")}
    for name, space in (("broken", "BOOM\n"), ("old-code", "STALE\n")):
        entry = tmp_path / "cache" / "sets" / name
        (entry / "web" / "assets").mkdir(parents=True)
        (entry / "web" / "assets" / "motion_space.json").write_text(space)
        (entry / ".whole").touch()
    Box.write(b.t / "crash.sh", "echo Traceback: boom >&2; exit 2\n")
    all_crash = pull(b, source="local", SP2_ASSETS_JUDGE=f"sh {b.t}/crash.sh", **env)
    assert all_crash.returncode == 73 and "Traceback: boom" in all_crash.stderr and "not judged" in all_crash.stderr, (all_crash.stdout, all_crash.stderr)
    assert "not fresh" not in all_crash.stdout and is_stale(b) and staged(b) == []
    Box.write(
        b.t / "mixed.sh",
        'grep -q BOOM "$1/motion_space.json" && { echo Traceback: boom >&2; exit 2; }\n'
        'grep -q STALE "$1/motion_space.json" && { echo refused: old build terms >&2; exit 1; }\nexit 0\n',
    )
    mixed = pull(b, source="local", SP2_ASSETS_JUDGE=f"sh {b.t}/mixed.sh", **env)
    assert mixed.returncode == 1 and "Traceback: boom" in mixed.stderr and "refused: old build terms" in mixed.stderr, (mixed.stdout, mixed.stderr)


def test_repairable_takes_a_copy_a_repair_would_make_fresh_even_after_a_fresh_search_found_none(tmp_path):
    """#915: `--repairable` asks the judge for copies `--repair` can remedy; the plain search's remembered "none" is not its answer."""
    b = Box(tmp_path)
    mark_stale(b)
    env = {"HOME": str(tmp_path / "home"), "SP2_PRODUCT_CACHE": str(tmp_path / "cache")}
    entry = tmp_path / "cache" / "sets" / "one-repair-away"
    (entry / "web" / "assets").mkdir(parents=True)
    (entry / "web" / "assets" / "motion_space.json").write_text("LAGGY\n")
    (entry / ".whole").touch()
    Box.write(
        b.t / "judge.sh",
        'if [ "$1" = --repairable ]; then shift; ok="kept|LAGGY"; else ok=kept; fi\n[ -f "$1/motion_space.json" ] && grep -qE "$ok" "$1/motion_space.json"\n',
    )
    judge = f"sh {b.t}/judge.sh"
    none = pull(b, source="local", SP2_ASSETS_JUDGE=judge, **env)
    assert none.returncode == 1 and is_stale(b), (none.stdout, none.stderr)
    took = pull(b, "--repairable", source="local", SP2_ASSETS_JUDGE=judge, **env)
    assert took.returncode == 0 and (b.repo / "web" / "assets" / "motion_space.json").read_text() == "LAGGY\n", (took.stdout, took.stderr)
