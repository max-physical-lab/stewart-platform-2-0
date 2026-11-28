"""source/assetsfresh.py (00 §13 X2): the gate asks the plant's own refusals, names the check that refused and its command, and
never looks at mtimes. The three checks are replaced by stubs here: the real files are not touched."""

from pathlib import Path

import pytest

from balance import fresh, plant
from source import assetsfresh, provenance


@pytest.fixture
def ok(monkeypatch):
    """Every check passes; each test then breaks one of them."""
    monkeypatch.setattr(plant, "_constrained", lambda xml: ("sig", None, None))
    monkeypatch.setattr(provenance, "check", lambda product, path=None, **k: None)
    monkeypatch.setattr(fresh, "check_fresh", lambda xml, signature, surveyed=True: None)


def test_fresh_passes(ok):
    assert assetsfresh.stale() is None


def test_motion_space_refusal_names_the_check_and_space(ok, monkeypatch):
    def refuse(xml):
        raise RuntimeError("stewart.xml is not constrained by assets/motion_space.json (old vs new): run `npm run space`")
    monkeypatch.setattr(plant, "_constrained", refuse)
    line = assetsfresh.stale() or ""
    assert line.startswith("stale assets (check: motion space") and "npm run space" in line and "\n" not in line


def test_build_refusal_names_the_check_and_assets(ok, monkeypatch):
    def refuse(product, path=None, **k):
        raise RuntimeError("assets/build is stale (cad/hardware.json changed since abc made it): run `npm run assets`")
    monkeypatch.setattr(provenance, "check", refuse)
    line = assetsfresh.stale() or ""
    assert "build content hashes" in line and "npm run assets" in line and "\n" not in line


def test_contacts_refusal_names_the_check_and_space(ok, monkeypatch):
    def refuse(xml, signature, surveyed=True):
        raise RuntimeError("the contacts of stewart.xml were not checked for assets/motion_space.json (None vs sig): run `npm run space`")
    monkeypatch.setattr(fresh, "check_fresh", refuse)
    line = assetsfresh.stale() or ""
    assert "balance/fresh.py" in line and "npm run space" in line and "\n" not in line


def test_the_runtime_order_is_kept(ok, monkeypatch):
    """The motion space is read first (the signature the contacts are checked against), then the build, then the contacts."""
    seen = []
    monkeypatch.setattr(plant, "_constrained", lambda xml: (seen.append("space"), ("sig", None, None))[1])
    monkeypatch.setattr(provenance, "check", lambda product, path=None, **k: seen.append("build"))
    monkeypatch.setattr(fresh, "check_fresh", lambda xml, signature, surveyed=True: seen.append(("contacts", signature)))
    assetsfresh.stale()
    assert seen == ["space", "build", ("contacts", "sig")]


def test_no_mtime_anywhere_in_the_check():
    """The check reads no file times (its docstring says so; the code does not)."""
    import ast
    tree = ast.parse(Path(assetsfresh.__file__).read_text())
    tree.body = [n for n in tree.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str))]
    code = ast.unparse(tree)  # (the docstrings say "mtime"; the code must not)
    assert not any(w in code for w in ("mtime", "getmtime", "st_m", ".stat(", "os.path.getmtime")), code


def test_cli_exit_status_and_one_line(ok, monkeypatch, capsys):
    monkeypatch.setattr(fresh, "check_fresh", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("contacts: run `npm run space`")))
    assert assetsfresh.main() == 1
    err = capsys.readouterr().err
    assert err.startswith("test:changed: stale assets") and err.count("\n") == 1 and "npm run space" in err


def test_cli_fresh_is_zero(ok, capsys):
    assert assetsfresh.main() == 0 and capsys.readouterr().err == ""
