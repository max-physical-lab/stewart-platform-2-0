"""tools/products_made.py: a table one machine measured (delivery, ball lag) reaches every other checkout with the same inputs over the branch cloud/made.
A real bare repository is the origin; the judge's words and the measuring are stand-ins, the key, the record and the git side are the real ones."""

import json
import subprocess
from pathlib import Path

import pytest

from source import assetsfresh, provenance
from tools import products_made as made

LAG_LINE = "ball_lag.json      stale: term balls (host.session.balllag; `npm run lag`)"
SPACE_LINE = "stale assets (check: motion space): assets/motion_space.json is not the space"


def git(cwd: Path, *a: str) -> str:
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def box(tmp_path, monkeypatch):
    """Two clones of one origin, each with a stale ball lag; `terms`: what the lag depends on now, the same in both."""
    for k, v in (("NAME", "t"), ("EMAIL", "t@t")):
        monkeypatch.setenv(f"GIT_AUTHOR_{k}", v)
        monkeypatch.setenv(f"GIT_COMMITTER_{k}", v)
    git(tmp_path, "init", "-q", "--bare", "origin")
    terms = {"balls": "new"}
    monkeypatch.setattr(provenance, "terms_now", lambda product, assets=None: dict(terms))
    for name in ("a", "b"):
        git(tmp_path, "clone", "-q", "origin", name)
        assets = tmp_path / name / "web" / "assets"
        assets.mkdir(parents=True)
        (assets / "rig.json").write_text('{"r": 1}')
        (assets / "ball_lag.json").write_text("OLD")
        entry = {"terms": {"balls": "old"}, "inputs": {"web/assets/rig.json": "x"}}
        (assets / "provenance.json").write_text(json.dumps({"ball_lag.json": entry, "build": {"of": name}}))

    def refusals(assets=None):
        a = assets or tmp_path / "a" / "web" / "assets"
        return [] if provenance.read(a / "provenance.json")["ball_lag.json"]["terms"] == terms else [LAG_LINE]

    monkeypatch.setattr(assetsfresh, "refusals", refusals)
    return tmp_path, terms


def measure(assets: Path, terms: dict, text: str = "NEW") -> None:
    (assets / "ball_lag.json").write_text(text)
    doc = provenance.read(assets / "provenance.json")
    doc["ball_lag.json"] = {"terms": dict(terms), "inputs": doc["ball_lag.json"]["inputs"]}
    (assets / "provenance.json").write_text(json.dumps(doc))


def assets_of(tmp: Path, name: str) -> Path:
    return tmp / name / "web" / "assets"


def test_a_published_table_is_taken_by_a_checkout_with_the_same_inputs(box):
    tmp, terms = box
    a, b = assets_of(tmp, "a"), assets_of(tmp, "b")
    measure(a, terms)
    assert made.publish(["ball_lag.json"], a, tmp / "a")
    assert made.take(b, tmp / "b") == ["ball_lag.json"]
    assert (b / "ball_lag.json").read_text() == "NEW"
    doc = provenance.read(b / "provenance.json")
    assert doc["ball_lag.json"]["terms"] == terms and doc["build"] == {
        "of": "b"
    }  # its record comes along, no other product's
    assert git(tmp / "origin", "for-each-ref", "--format=%(refname)") == "refs/heads/cloud/made"


@pytest.mark.parametrize("differs", ["a term", "a built input"])
def test_a_table_of_other_inputs_is_not_taken(box, differs):
    tmp, terms = box
    a, b = assets_of(tmp, "a"), assets_of(tmp, "b")
    measure(a, terms)
    assert made.publish(["ball_lag.json"], a, tmp / "a")
    if differs == "a term":
        terms["balls"] = "newer"
    else:
        (b / "rig.json").write_text('{"r": 2}')
    assert made.take(b, tmp / "b") == [] and (b / "ball_lag.json").read_text() == "OLD"


def test_a_table_that_is_not_the_bytes_its_sha256_names_is_not_taken(box, capsys, monkeypatch):
    tmp, terms = box
    a, b = assets_of(tmp, "a"), assets_of(tmp, "b")
    measure(a, terms)
    real = made.packed
    monkeypatch.setattr(made, "packed", lambda *x: real(*x).replace(b'"NEW"', b'"BAD"'))
    assert made.publish(["ball_lag.json"], a, tmp / "a")
    assert made.take(b, tmp / "b") == [] and (b / "ball_lag.json").read_text() == "OLD"
    assert "sha256" in capsys.readouterr().err


def test_nothing_is_fetched_for_a_copy_whose_other_products_are_stale(box, monkeypatch):
    tmp, _ = box
    monkeypatch.setattr(assetsfresh, "refusals", lambda assets=None: [LAG_LINE, SPACE_LINE])
    monkeypatch.setattr(made, "tip", lambda root: pytest.fail("asked the origin"))
    assert made.take(assets_of(tmp, "b"), tmp / "b") == []


def test_two_machines_that_publish_at_once_both_land_and_the_first_table_of_a_key_stays(box, monkeypatch):
    tmp, terms = box
    a, b = assets_of(tmp, "a"), assets_of(tmp, "b")
    measure(a, terms)
    measure(b, terms, "SECOND")
    behind = made.tip(tmp / "b")  # b looked before a pushed
    assert made.publish(["ball_lag.json"], a, tmp / "a")
    real, seen = made.tip, []
    monkeypatch.setattr(made, "tip", lambda root: seen.append(1) or (behind if len(seen) == 1 else real(root)))
    assert made.publish(["ball_lag.json"], b, tmp / "b") and len(seen) == 2
    names = git(tmp / "origin", "ls-tree", "--name-only", "cloud/made").splitlines()
    assert len(names) == 1 and "NEW" in git(tmp / "origin", "show", f"cloud/made:{names[0]}")


def test_the_newest_tables_of_each_product_stay_and_the_older_ones_go(box, monkeypatch):
    tmp, terms = box
    a = assets_of(tmp, "a")
    monkeypatch.setattr(made, "KEEP", 2)
    stamps = iter(["20260101T000000Z", "20260102T000000Z", "20260103T000000Z"])
    monkeypatch.setattr(made, "now", lambda: next(stamps))
    for i in range(3):
        terms["balls"] = i
        measure(a, terms, f"T{i}")
        assert made.publish(["ball_lag.json"], a, tmp / "a")
    names = git(tmp / "origin", "ls-tree", "--name-only", "cloud/made").splitlines()
    assert [n.split("-")[1] for n in names] == ["20260102T000000Z", "20260103T000000Z"]


def test_an_origin_that_refuses_the_push_is_said_and_the_table_stays_here(box, capsys):
    tmp, terms = box
    a = assets_of(tmp, "a")
    measure(a, terms)
    hook = tmp / "origin" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho no >&2; exit 1\n")
    hook.chmod(0o755)
    assert not made.publish(["ball_lag.json"], a, tmp / "a")
    assert "not shared" in capsys.readouterr().err and (a / "ball_lag.json").read_text() == "NEW"


def test_remake_measures_what_is_stale_and_shares_it(box, monkeypatch):
    tmp, terms = box
    a = assets_of(tmp, "a")

    def remedy():
        measure(a, terms)
        return []

    monkeypatch.setattr(assetsfresh, "remedy", remedy)
    assert made.remake(a, tmp / "a") == []
    assert made.take(assets_of(tmp, "b"), tmp / "b") == ["ball_lag.json"]


def test_remake_shares_nothing_while_the_judge_still_refuses(box, monkeypatch):
    tmp, _ = box
    monkeypatch.setattr(assetsfresh, "remedy", lambda: [LAG_LINE])
    assert made.remake(assets_of(tmp, "a"), tmp / "a") == [LAG_LINE]
    assert git(tmp / "origin", "for-each-ref") == ""


def test_an_origin_that_does_not_answer_is_one_line_and_leaves_the_copy(box, capsys, monkeypatch):
    tmp, _ = box
    b = assets_of(tmp, "b")
    git(tmp / "b", "remote", "set-url", "origin", str(tmp / "gone"))
    monkeypatch.setattr(made.take, "__defaults__", (tmp / "b",))
    assert made.main(["take", str(b)]) == 1 and (b / "ball_lag.json").read_text() == "OLD"
    assert "could not be read" in capsys.readouterr().err
