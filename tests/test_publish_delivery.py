"""assets/publish.py (#581): a measured delivery table is left in the main checkout of this Mac, and stays only when the main checkout's own
judge accepts it. Real git worktrees; the judge is a stand-in (its real one is assets.assetsfresh run in the main checkout)."""

import json
import subprocess
from pathlib import Path

import pytest

from assets import publish


def git(cwd: Path, *a: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def pair(tmp_path):
    main, wt = tmp_path / "main", tmp_path / "wt"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "x").write_text("x")
    git(main, "add", "x")
    git(main, "commit", "-q", "-m", "x")
    git(main, "worktree", "add", "-q", str(wt))
    for root, table, entry in ((main, "OLD", "old"), (wt, "NEW", "new")):
        a = root / "web" / "assets"
        a.mkdir(parents=True)
        (a / "delivery.json").write_text(table)
        (a / "provenance.json").write_text(
            json.dumps({"delivery.json": {"code": entry}, "build": {"code": f"{entry}-build"}})
        )
    return main, wt


def takes_new(main: Path):
    """A judge of the main checkout that accepts the new table and refuses the old one (what the real one does for the same timing code)."""
    return lambda m: (
        []
        if (m / "web" / "assets" / "delivery.json").read_text() == "NEW"
        else ["stale assets (check: delivery): the old table"]
    )


def run(pair, ask):
    main, wt = pair
    return publish.delivery(wt / "web" / "assets", wt, ask)


def test_an_accepted_table_and_only_its_record_are_left_in_the_main_checkout(pair):
    main, _ = pair
    msg = run(pair, takes_new(main))
    a = main / "web" / "assets"
    assert (a / "delivery.json").read_text() == "NEW" and "left in" in msg
    doc = json.loads((a / "provenance.json").read_text())
    assert doc["delivery.json"] == {"code": "new"} and doc["build"] == {
        "code": "old-build"
    }  # the main checkout's other records stay its own


def test_a_table_the_main_checkouts_judge_refuses_is_put_back_as_it_was(pair):
    main, _ = pair
    a = main / "web" / "assets"
    before = ((a / "delivery.json").read_bytes(), (a / "provenance.json").read_bytes())
    msg = run(pair, lambda m: ["stale assets (check: delivery, host/machine/timing.py): terms differ"])
    assert ((a / "delivery.json").read_bytes(), (a / "provenance.json").read_bytes()) == before
    assert "put back" in msg and "terms differ" in msg


def test_a_judge_that_crashes_is_a_refusal_not_an_acceptance(pair):
    main, _ = pair

    def boom(m):
        raise OSError("no uv")

    msg = run(pair, boom)  # (it crashes before the write too: nothing is held fresh)
    assert (main / "web" / "assets" / "delivery.json").read_text() == "OLD" and "put back" in msg and "no uv" in msg


def test_a_main_checkout_that_is_fresh_already_is_not_written(pair):
    main, _ = pair
    a = main / "web" / "assets"
    seen = []
    msg = run(
        pair, lambda m: seen.append(m) or []
    )  # the judge is asked once, before anything is written, and says fresh
    assert (a / "delivery.json").read_text() == "OLD" and "already holds" in msg and seen == [main]


def test_the_main_checkout_publishes_to_nobody(pair):
    main, _ = pair
    assert "this is the main checkout" in publish.delivery(main / "web" / "assets", main, lambda m: [])


def test_nothing_to_leave_it_in_or_nothing_measured_is_said_and_changes_nothing(pair, tmp_path):
    main, wt = pair
    (wt / "web" / "assets" / "provenance.json").write_text("{}")  # measured nowhere
    assert "left where it is" in run(pair, takes_new(main))
    assert (main / "web" / "assets" / "delivery.json").read_text() == "OLD"
    plain = tmp_path / "plain"
    (plain / "web" / "assets").mkdir(parents=True)
    assert "not a git checkout" in publish.delivery(plain / "web" / "assets", plain, lambda m: [])


def test_the_judge_asks_only_about_the_delivery(monkeypatch, tmp_path):
    class R:
        returncode, stdout = 1, ""
        stderr = "stale assets (check: build): x\nstale assets (check: delivery, host/machine/timing.py): y\nbad delivery.json z\n"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R())
    assert publish.judge(tmp_path) == [
        "stale assets (check: delivery, host/machine/timing.py): y",
        "bad delivery.json z",
    ]
    R.returncode = 2
    assert "did not run" in publish.judge(tmp_path)[0]


def test_a_fresh_set_is_kept_whole_and_a_stale_one_is_not(tmp_path, monkeypatch):
    """#797: tools/assets-pull.sh local takes these, after the checkout that made them is gone."""
    monkeypatch.setenv("SP2_PRODUCT_CACHE", str(tmp_path / "cache"))
    assets = tmp_path / "co" / "web" / "assets"
    (assets / "meshes").mkdir(parents=True)
    (assets / "meshes" / "a.bin").write_bytes(b"mesh")
    (tmp_path / "co" / "cad" / "out").mkdir(parents=True)
    (tmp_path / "co" / "cad" / "out" / "plate.step").write_text("step")
    sets = tmp_path / "cache" / "sets"
    assert (
        "not fresh" in publish.keep_set(assets, tmp_path / "co", refusals=lambda: ["stale: build"])
        and not sets.exists()
    )
    publish.keep_set(assets, tmp_path / "co", refusals=list)
    publish.keep_set(assets, tmp_path / "co", refusals=list)  # the same content: one set
    [entry] = [p for p in sets.iterdir() if p.is_dir()]
    assert (entry / "web" / "assets" / "meshes" / "a.bin").read_bytes() == b"mesh"
    assert (entry / "cad" / "out" / "plate.step").read_text() == "step" and (entry / ".whole").is_file()


def test_a_set_is_made_under_its_lock_and_named_by_cad_out_too(tmp_path, monkeypatch):
    """#829: a second checkout waits for the one that is copying, and the same web/assets with another cad/out is another set."""
    import fcntl

    from source import kept

    monkeypatch.setenv("SP2_PRODUCT_CACHE", str(tmp_path / "cache"))
    assets, out = tmp_path / "co" / "web" / "assets", tmp_path / "co" / "cad" / "out"
    assets.mkdir(parents=True)
    out.mkdir(parents=True)
    (assets / "rig.json").write_text("{}")
    (out / "plate.step").write_text("one")
    sets = tmp_path / "cache" / "sets"
    publish.keep_set(assets, tmp_path / "co", refusals=list)
    [first] = [p for p in sets.iterdir() if p.is_dir()]
    held = open(sets / f"{first.name}.lock", "w")  # closed by the waiter's sleep
    fcntl.flock(held, fcntl.LOCK_EX)
    waited = []
    monkeypatch.setattr(kept.time, "sleep", lambda s: (waited.append(s), held.close()))
    assert "set kept" in publish.keep_set(assets, tmp_path / "co", refusals=list) and waited
    (out / "plate.step").write_text("two")
    publish.keep_set(assets, tmp_path / "co", refusals=list)
    assert len([p for p in sets.iterdir() if p.is_dir()]) == 2
