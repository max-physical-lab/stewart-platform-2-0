"""provenance JSON (generated in web/assets/) (source/provenance.py): who made each product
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
    h = names["twin/materials.json"]
    assert (
        list(names) == ["twin/materials.json"]
        and h.startswith(provenance.SEMANTIC)
        and len(h) == len(provenance.SEMANTIC) + 16
    )


def _stale_limits_record():
    from space import limits
    from space.terms import limits_terms

    provenance.record(
        "joint_limits.json",
        "space limits",
        "npm run limits",
        ["space/limits.py"],
        [],
        {**limits_terms(), "step": limits.STEP / 2},
    )


def test_limits_swept_under_other_terms_are_refused(at):
    from space import limits_load

    _stale_limits_record()
    with pytest.raises(RuntimeError, match=r"joint_limits.json is stale \(term step"):
        limits_load.checked({"signature": "", "table": []})


def test_assets_limits_swept_under_other_terms_are_refused(at, tmp_path, monkeypatch):
    """from_assets (the built file every production reader loads) refuses a stale record too."""
    from space import limits_load
    from core import paths

    _stale_limits_record()
    f = tmp_path / "joint_limits.json"
    f.write_text('{"signature": "", "table": []}')
    monkeypatch.setattr(paths, "joint_limits_json", lambda: f)
    with pytest.raises(RuntimeError, match=r"joint_limits.json is stale"):
        limits_load.from_assets({}, None)


def test_assets_linked_from_another_checkout_keep_their_names(tmp_path, monkeypatch):
    """A worktree's web/assets may be a link to the main checkout's: same names, same hashes."""
    real = tmp_path / "assets"
    real.mkdir()
    (real / "rig.json").write_text("{}")
    link = tmp_path / "root" / "web" / "assets"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    monkeypatch.setattr(provenance, "ROOT", tmp_path / "root")
    assert provenance.digests([link / "rig.json"]) == {"web/assets/rig.json": provenance.content(real / "rig.json")}


def test_a_json_inputs_note_is_not_in_its_hash(at):
    tmp, _ = at
    src = tmp / "design.json"
    src.write_text(json.dumps({"r": 140.0, "note": "why"}))
    e = provenance.record("x.json", "p", "r", ["source/provenance.py"], [src])
    assert next(iter(e["inputs"].values())).startswith(provenance.SEMANTIC)
    src.write_text(json.dumps({"note": "reworded", "r": 140.0}, indent=2))  # prose and layout: the same data
    provenance.check("x.json")
    src.write_text(json.dumps({"r": 141.0, "note": "reworded"}))
    assert provenance.stale("x.json") == [str(src.resolve())]


def test_an_older_record_holds_by_its_bytes_until_upgraded(at):
    tmp, _ = at
    src = tmp / "design.json"
    src.write_text('{"r": 140.0, "note": "why"}')
    name = str(src.resolve())
    provenance.record("x.json", "p", "r", ["source/provenance.py"], [src])
    doc = provenance.read()
    doc["x.json"]["inputs"][name] = provenance.sha(src)  # as recorded before j1: the bytes' hash
    (tmp / "provenance.json").write_text(json.dumps(doc))
    provenance.check("x.json")  # the bytes hold
    assert provenance.upgrade() == [f"x.json: {name}"] and provenance.upgrade() == []
    src.write_text('{"r": 140.0, "note": "reworded"}')
    provenance.check("x.json")  # upgraded: the note is free
    doc = provenance.read()
    doc["x.json"]["inputs"][name] = "0" * 16  # an older record whose bytes no longer match: left as it is
    (tmp / "provenance.json").write_text(json.dumps(doc))
    assert provenance.upgrade() == [] and provenance.stale("x.json") == [name]


def test_the_build_reads_no_doc_key():
    """DOC_KEYS stay out of the hash only because the producer of the JSON inputs never reads them (twin/build.py's closure)."""
    import re

    from source import closure

    keys = "|".join(sorted(provenance.DOC_KEYS))
    pat = re.compile(rf"""\[\s*["']({keys})["']\s*\]|\.get\(\s*["']({keys})["']""")
    files = closure.imports(["twin/build.py"])
    assert files and not [f for f in files if pat.search((provenance.ROOT / f).read_text())]


def test_an_upgrade_reads_the_inputs_of_the_checkout_that_holds_the_file(tmp_path):
    other = tmp_path / "deploy"  # another checkout: its own cad output, not this one's
    (other / "cad").mkdir(parents=True)
    (other / "web" / "assets").mkdir(parents=True)
    (other / "cad" / "x.json").write_text('{"r": 1, "note": "old"}')
    prov = other / "web" / "assets" / "provenance.json"
    prov.write_text(json.dumps({"build": {"inputs": {"cad/x.json": provenance.sha(other / "cad" / "x.json")}}}))
    assert provenance.upgrade(prov) == ["build: cad/x.json"]
    assert json.loads(prov.read_text())["build"]["inputs"]["cad/x.json"] == provenance.content(other / "cad" / "x.json")


def test_a_c_source_hashes_without_its_comments(tmp_path):
    """A comment, a trailing blank or a blank line changes no C source's hash; code, or a comment marker inside a string, does."""
    src = tmp_path / "fw.c"
    base = '#define A 1 /* a\n   b */\nint x = 2; // two\nconst char *s = "/* kept */";\n'
    hashes = {}
    for name, text in {
        "base": base,
        "comments": '#define A 1 /* reworded,\n longer */\n\nint x = 2;   // 2\nconst char *s = "/* kept */";  \n',
        "code": base.replace("x = 2", "x = 3"),
        "string": base.replace("/* kept */", "/* changed */"),
    }.items():
        src.write_text(text)
        hashes[name] = provenance.content(src)
        assert hashes[name].startswith(provenance.C_SEMANTIC)
    assert (
        hashes["comments"] == hashes["base"] and hashes["code"] != hashes["base"] and hashes["string"] != hashes["base"]
    )


def test_a_staged_copys_built_inputs_are_read_under_its_own_checkout(tmp_path):
    """#166: a peer's copy staged as <stage>/web/assets is judged by its own built inputs (rig under the stage), while a source input is
    still read against this checkout."""
    stage = tmp_path / "stage"
    (stage / "web" / "assets").mkdir(parents=True)
    rig = stage / "web" / "assets" / "rig.json"
    rig.write_text('{"r": 1}')
    prov = stage / "web" / "assets" / "provenance.json"
    entry = {
        "producer": "p",
        "rerun": "npm run x",
        "commit": "c",
        "roots": [],
        "code": "x",
        "terms": {},
        "platform": "p",
        "inputs": {"web/assets/rig.json": provenance.content(rig)},
    }
    prov.write_text(json.dumps({"x.json": entry}))
    assert provenance.stale("x.json", path=prov) == []
    rig.write_text('{"r": 2}')
    assert provenance.stale("x.json", path=prov) == ["web/assets/rig.json"]


def test_a_term_with_an_absent_input_reports_stale_instead_of_crashing(tmp_path):
    """#167: a fresh checkout has the provenance record but no servo fit, which the delivery product's timing term reads. The term is absent
    (never a FileNotFoundError), so the report says the product is stale, naming the file, and the report does not raise."""
    entry = {
        "producer": "host.session.delivery",
        "rerun": "npm run delivery",
        "commit": "abc",
        "roots": [],
        "code": provenance.code([]),
        "inputs": {},
        "terms": {"rate": 1},
        "platform": "p",
    }
    prov = tmp_path / "provenance.json"
    prov.write_text(json.dumps({"delivery.json": entry}))
    assert provenance.terms_now("delivery.json", tmp_path) == {"absent servo.json": True}
    lines = provenance.report(prov)
    assert len(lines) == 1 and " stale: term absent servo.json" in lines[0], lines
    assert provenance.stale_lines(lines) == lines
