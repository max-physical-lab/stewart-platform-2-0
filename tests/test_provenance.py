"""web/assets/provenance.json (source/provenance.py): who made each product
from what; a reader refuses a product whose inputs or terms changed since,
and takes one without a record as it is."""

import json

import pytest

from source import provenance


@pytest.fixture
def at(tmp_path, monkeypatch):
    """A provenance file of its own (the module's PATH, read late), and an input."""
    monkeypatch.setattr(provenance, "PATH", tmp_path / "provenance.json")
    src = tmp_path / "input.txt"
    src.write_text("a")
    return tmp_path, src


def test_a_product_without_a_record_is_taken(at):
    assert provenance.stale("x.json", terms={"k": 1}) == []
    provenance.check("x.json", terms={"k": 1})


def test_an_input_or_a_term_changed_since_refuses_it(at):
    tmp, src = at
    e = provenance.record("x.json", "maker", "npm run x", ["source/provenance.py"], [src], {"k": 1, "z": [1, 2]})
    assert e["code"] and e["commit"] and e["inputs"] == {str(src.resolve()): provenance.sha(src)}
    provenance.check("x.json", terms={"k": 1, "z": (1, 2)})  # as JSON has it
    assert provenance.stale("x.json", terms={"k": 2, "z": [1, 2]}) == ["term k"]
    src.write_text("b")
    with pytest.raises(RuntimeError, match=r"input.txt.*changed since.*run `npm run x`"):
        provenance.check("x.json")
    assert json.loads((tmp / "provenance.json").read_text())["x.json"]["producer"] == "maker"


def test_records_of_other_products_are_kept(at):
    _, src = at
    provenance.record("a", "p", "r", ["source/provenance.py"], [src])
    provenance.record("b", "p", "r", ["source/provenance.py"], [])
    assert set(provenance.read()) == {"a", "b"}


def test_repo_inputs_are_named_and_read_from_this_checkout():
    names = provenance.digests([provenance.ROOT / "twin" / "materials.json"])
    assert names == provenance.digests(["twin/materials.json"])  # a recorded name, resolved under ROOT
    assert list(names) == ["twin/materials.json"] and len(names["twin/materials.json"]) == 16


def test_limits_swept_under_other_terms_are_refused(at, monkeypatch):
    from space import limits  # noqa: PLC0415

    provenance.record("joint_limits.json", "space limits", "npm run limits", ["space/limits.py"], [],
                      {**limits.terms(), "step": limits.STEP / 2})
    with pytest.raises(RuntimeError, match=r"joint_limits.json is stale \(term step"):
        limits.Limits({"signature": "", "table": []}, {})


def test_assets_linked_from_another_checkout_keep_their_names(tmp_path, monkeypatch):
    """A worktree's web/assets may be a link to the main checkout's: same names, same hashes."""
    real = tmp_path / "assets"
    real.mkdir()
    (real / "rig.json").write_text("{}")
    link = tmp_path / "root" / "web" / "assets"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    monkeypatch.setattr(provenance, "ROOT", tmp_path / "root")
    assert provenance.digests([link / "rig.json"]) == {"web/assets/rig.json": provenance.sha(real / "rig.json")}
