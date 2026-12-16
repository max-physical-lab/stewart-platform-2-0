"""source/kept.py (#737): one signature is made once on this machine and copied after; another signature, a signature that moved
while it was made, or SP2_REMAKE makes it again."""

import os

import pytest

from source import kept


@pytest.fixture
def shared(tmp_path, monkeypatch):
    """(run(checkout) -> (copied, the file's text), the makes, the signature's terms)."""
    monkeypatch.setenv("SP2_PRODUCT_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("SP2_REMAKE", raising=False)
    makes, terms = [], {"rate": 1}

    def run(name, during=lambda: None):
        out = tmp_path / name / "p.bin"
        out.parent.mkdir(exist_ok=True)

        def build():
            makes.append(name)
            out.write_text(f"made {len(makes)}")
            during()

        copied = kept.make("p.bin", [out], lambda: dict(terms), build)
        return copied, out.read_text()

    return run, makes, terms


def test_a_second_checkout_takes_what_the_first_made(shared):
    run, makes, _ = shared
    assert run("a") == (False, "made 1") and run("b") == (True, "made 1") and makes == ["a"]


def test_another_signature_is_made(shared):
    run, makes, terms = shared
    run("a")
    terms["rate"] = 2
    assert run("b") == (False, "made 2")


def test_a_signature_that_moves_while_it_is_made_is_not_kept(shared):
    run, makes, terms = shared
    run("a", during=lambda: terms.update(rate=2))
    terms["rate"] = 1
    assert run("b") == (False, "made 2")


def test_remake_makes_again_and_keeps_the_new_result(shared, monkeypatch):
    run, makes, _ = shared
    run("a")
    monkeypatch.setenv("SP2_REMAKE", "1")
    assert run("b") == (False, "made 2")
    monkeypatch.delenv("SP2_REMAKE")
    assert run("c") == (True, "made 2")


def test_an_entry_a_dead_maker_left_incomplete_is_made_again(shared, tmp_path):
    run, _, _ = shared
    run("a")
    next((tmp_path / "cache" / "p.bin").glob(f"*/{kept.WHOLE}")).unlink()
    assert run("b") == (False, "made 2")


def test_a_directory_is_kept_with_everything_under_it(shared, tmp_path):
    def make_in(out):
        def build():
            (out / "meshes").mkdir(parents=True)
            (out / "meshes" / "m.stl").write_text("mesh")

        return kept.make("tree", [out], lambda: 1, build)

    for name, copied in (("a", False), ("b", True)):
        out = tmp_path / name / "stage"
        assert make_in(out) is copied
        assert (out / "meshes" / "m.stl").read_text() == "mesh"


def test_only_the_newest_used_signatures_stay(shared, tmp_path):
    run, _, terms = shared
    for rate in range(kept.KEEP + 2):
        terms["rate"] = rate
        run("a")
        entries = [p for p in (tmp_path / "cache" / "p.bin").iterdir() if p.is_dir()]
        os.utime(
            max(entries, key=lambda p: p.stat().st_ctime), (rate, rate)
        )  # (the order is the test's, not the clock's)
    assert len([p for p in (tmp_path / "cache" / "p.bin").iterdir() if p.is_dir()]) == kept.KEEP


def test_a_test_run_never_keeps_into_the_machines_cache():
    assert "sp2-test-state-" in os.environ["SP2_PRODUCT_CACHE"]
