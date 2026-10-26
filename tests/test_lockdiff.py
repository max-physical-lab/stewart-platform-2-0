"""source/lockdiff.py on a scratch repo: a pyproject/uv.lock diff that only adds the hwc dependency selects the test files
declaring SELECTED_BY = ("hwc-dependency",), any other change to either file is still every test."""

import subprocess

import pytest

from source import affected, lockdiff

PYPROJECT = '[project]\nname = "app"\nversion = "0"\ndependencies = [\n    "numpy>=2",\n]\n'
LOCK = ('version = 1\n\n[[package]]\nname = "numpy"\nversion = "2.0"\n\n'
        '[[package]]\nname = "app"\nversion = "0"\nsource = { virtual = "." }\ndependencies = [\n    { name = "numpy" },\n]\n\n'
        '[package.metadata]\nrequires-dist = [{ name = "numpy", specifier = ">=2" }]\n')
HWC_PYPROJECT = PYPROJECT.replace('    "numpy>=2",\n', '    "numpy>=2",\n    "hwc",\n') + '\n[tool.uv.sources]\nhwc = { path = "../hw-console", editable = true }\n'
HWC_LOCK = (LOCK.replace("    { name = \"numpy\" },\n]", "    { name = \"hwc\" },\n    { name = \"numpy\" },\n]")
            .replace('requires-dist = [{ name = "numpy"', 'requires-dist = [{ name = "hwc", editable = "../hw-console" }, { name = "numpy"')
            + '\n[[package]]\nname = "hwc"\nversion = "0.1"\nsource = { editable = "../hw-console" }\ndependencies = [\n    { name = "jsonschema" },\n]\n'
            + '\n[[package]]\nname = "jsonschema"\nversion = "4"\n')


@pytest.fixture
def repo(tmp_path, monkeypatch):
    files = {"pyproject.toml": PYPROJECT, "uv.lock": LOCK, "pkg/__init__.py": "", "tests/conftest.py": "",
             "tests/test_app.py": "import pkg\n", "tests/test_web.py": "SELECTED_BY = ('hwc-dependency',)\n"}
    for f, text in files.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(text)
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    monkeypatch.setattr(affected, "ROOT", tmp_path)
    monkeypatch.setattr(affected, "STAMP", tmp_path / ".pytest_cache" / "sp2-products.json")
    affected.files.cache_clear()
    yield tmp_path
    affected.files.cache_clear()


def pick(repo):
    affected.files.cache_clear()
    return [t.removeprefix("tests/") for t in affected.select("HEAD")]


def test_adding_hwc_is_not_every_test(repo):
    (repo / "pyproject.toml").write_text(HWC_PYPROJECT)
    (repo / "uv.lock").write_text(HWC_LOCK)
    assert pick(repo) == ["test_web.py"]
    assert lockdiff.narrow(repo, "HEAD", {"uv.lock", "pyproject.toml", "pkg/a.py"}) == {lockdiff.HWC_DEP, "pkg/a.py"}


def test_a_changed_pin_or_another_dependency_is_still_every_test(repo):
    (repo / "pyproject.toml").write_text(HWC_PYPROJECT.replace("numpy>=2", "numpy>=2.1"))
    (repo / "uv.lock").write_text(HWC_LOCK)
    assert pick(repo) == ["test_app.py", "test_web.py"]
    (repo / "pyproject.toml").write_text(HWC_PYPROJECT)
    (repo / "uv.lock").write_text(HWC_LOCK.replace('version = "2.0"', 'version = "2.1"'))  # numpy moved
    assert pick(repo) == ["test_app.py", "test_web.py"]


def test_conftest_with_the_hwc_change_is_still_every_test(repo):
    (repo / "pyproject.toml").write_text(HWC_PYPROJECT)
    (repo / "tests/conftest.py").write_text("X = 1\n")
    assert pick(repo) == ["test_app.py", "test_web.py"]
