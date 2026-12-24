"""deploy/ship-set.sh (#836): a kept set of built products goes into felix's product cache whole or not at all, so felix's prepare takes it and builds
nothing. The remote side is a shim of ssh that runs the command under another HOME."""

import json
import math
import os
import subprocess
import tomllib
from pathlib import Path

import pytest

from tests.deploy_harness import DEPLOY, MODES_HOLD, ROOT, shims

SSH = """while [ "$1" = -o ]; do shift 2; done
shift
HOME="$FAKE_FELIX" exec sh -c "$*\""""


def felix_addr() -> str:
    ops = json.loads((DEPLOY / "ops.json").read_text())
    return next(h["ssh"] for h in ops["hosts"].values() if h.get("role") == "primary")


def a_set(tmp: Path, name: str = "abc123", whole: bool = True) -> Path:
    e = tmp / "mine" / ".cache/sp2-products/sets" / name
    (e / "web/assets").mkdir(parents=True)
    (e / "web/assets/rig.json").write_text('{"rig": 1}')
    (e / "cad/out").mkdir(parents=True)
    (e / "cad/out/a.step").write_text("step")
    if whole:
        (e / ".whole").write_text("")
    return e


def ship(tmp: Path, entry: Path, ssh: str = SSH, ifconfig: str = ":"):
    (tmp / "felix").mkdir(exist_ok=True)
    (tmp / "mine").mkdir(exist_ok=True)
    env = {**shims(tmp, ssh=ssh, ifconfig=ifconfig), "HOME": str(tmp / "mine"), "FAKE_FELIX": str(tmp / "felix")}
    env.pop("SP2_PRODUCT_CACHE", None)
    return subprocess.run(
        [*MODES_HOLD, "sh", str(DEPLOY / "ship-set.sh"), str(entry)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        cwd=ROOT,
    )


def theirs(tmp: Path) -> Path:
    return tmp / "felix/.cache/sp2-products/sets"


def test_a_whole_set_arrives_whole_and_leaves_no_staging(tmp_path):
    r = ship(tmp_path, a_set(tmp_path))
    assert r.returncode == 0 and "shipped the set abc123" in r.stderr, r.stdout + r.stderr
    got = theirs(tmp_path) / "abc123"
    assert (
        (got / ".whole").is_file()
        and (got / "web/assets/rig.json").read_text() == '{"rig": 1}'
        and (got / "cad/out/a.step").read_text() == "step"
    )
    assert [p.name for p in theirs(tmp_path).iterdir()] == ["abc123"]  # (no .in.* staging dir stays)


def test_a_set_felix_holds_whole_is_not_sent_again(tmp_path):
    (theirs(tmp_path) / "abc123").mkdir(parents=True)
    (theirs(tmp_path) / "abc123/.whole").write_text("")
    (theirs(tmp_path) / "abc123/marker").write_text("theirs")
    r = ship(tmp_path, a_set(tmp_path))
    assert r.returncode == 0 and "holds the set abc123 already" in r.stderr, r.stderr
    assert (theirs(tmp_path) / "abc123/marker").read_text() == "theirs" and not (
        theirs(tmp_path) / "abc123/web"
    ).exists()


def test_a_half_entry_left_by_a_dead_maker_is_replaced(tmp_path):
    (theirs(tmp_path) / "abc123/web").mkdir(parents=True)  # no .whole: a maker that died
    r = ship(tmp_path, a_set(tmp_path))
    assert r.returncode == 0, r.stderr
    assert (theirs(tmp_path) / "abc123/.whole").is_file() and (
        theirs(tmp_path) / "abc123/web/assets/rig.json"
    ).is_file()


def test_a_set_without_its_marker_is_not_shipped(tmp_path):
    r = ship(tmp_path, a_set(tmp_path, whole=False))
    assert r.returncode == 1 and "not a finished set" in r.stderr and not theirs(tmp_path).exists(), r.stderr


def test_a_transfer_that_dies_places_nothing(tmp_path):
    cut = 'case "$*" in *"set -e"*) cat >/dev/null; exit 7;; esac\nexit 1'  # the held check says no; the transfer dies before it finishes
    r = ship(tmp_path, a_set(tmp_path), ssh=cut)
    assert r.returncode == 1 and "transfer to" in r.stderr, r.stderr
    assert not (theirs(tmp_path) / "abc123").exists()


def test_a_set_this_mac_could_not_archive_whole_places_nothing(tmp_path):
    e = a_set(tmp_path)
    (e / "web/assets/rig.json").chmod(0)  # tar skips it, goes on, and exits non-zero
    r = ship(tmp_path, e)
    assert r.returncode == 1 and "could not archive" in r.stderr, r.stdout + r.stderr
    assert not (theirs(tmp_path) / "abc123").exists()


def test_felix_not_answering_is_69(tmp_path):
    r = ship(tmp_path, a_set(tmp_path), ssh="exit 255")
    assert r.returncode == 69 and "does not answer ssh" in r.stderr, r.stderr


def test_on_felix_itself_nothing_is_shipped(tmp_path):
    host = felix_addr().split("@")[-1]
    r = ship(tmp_path, a_set(tmp_path), ifconfig=f"echo '\tinet {host} netmask 0xffffffff'")
    assert r.returncode == 0 and "nothing to ship" in r.stderr and not theirs(tmp_path).exists(), r.stderr


def test_the_deploy_build_task_builds_on_oscar_and_ships():
    """The declaration: the build needs a Mac (any: Linux meshes differ, jobdesk picks one with room) and runs the shipping build, sized for its measured peak."""
    block = (ROOT / ".jobdesk.toml").read_text().split("[task.deploy-build]")[1].split("\n[")[0]
    assert (
        'needs = ["darwin"]' in block
        and "deploy/build-assets.sh --staged --ship" in block
        and os.path.exists(ROOT / "deploy/ship-set.sh")
    )


TASKS = tomllib.loads((ROOT / ".jobdesk.toml").read_text())["task"]
DECLARED = TASKS["asset-full"]  # the size of a full build


def test_only_the_full_build_is_sized_for_one():
    """deploy-build was one task sized by its rarest step: a 21 s run that found a fresh copy waited for 5.7 GB and drained oscar (12-14)."""
    assert TASKS["deploy-build"]["gb"] < 2 < 5 < DECLARED["gb"]


@pytest.mark.parametrize(
    ("half_gb", "workers", "refused"),
    [(math.ceil(2 * DECLARED["gb"]), DECLARED["cpu"], False), (4, 2, False), (3, 2, True), (8, 1, True)],
)
def test_build_assets_is_refused_only_where_it_would_build_with_one_process(half_gb, workers, refused):
    """The declared deploy-build size passes; no sha is given, so a run that passes the check stops at the usage line."""
    env = os.environ | {"SP2_LANE_HELD": str(half_gb), "SP2_WORKERS": str(workers)}
    r = subprocess.run(
        ["sh", "deploy/deploy-felix.sh", "--prepare-only", "", "--build-assets"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 64 and ("with one process" in r.stderr) == refused and ("usage:" in r.stderr) != refused, (
        r.stderr
    )
