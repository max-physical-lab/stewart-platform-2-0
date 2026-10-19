"""source/affected.py on a scratch repo: which test files a change selects, at
which distance, through imports, named files, node scripts, fixtures, deleted
modules, declared globs and rebuilt build products."""

import subprocess

import pytest

from source import affected

FILES = {
    "pkg/__init__.py": "",
    "pkg/a.py": "A = 1\n",
    "pkg/b.py": "from .a import A\nB = A\n",
    "pkg/c.py": "C = 1\n",
    "pkg/gone.py": "G = 1\n",
    "pkg/tool.py": "print(1)\n",
    "web/lib.js": "export const x = 1;\n",
    "tests/run.mjs": "import { x } from '../web/lib.js';\nconsole.log(x);\n",
    "tests/conftest.py": "import pytest\n\n@pytest.fixture\ndef thing():\n    from pkg.c import C\n    return C\n",
    "tests/test_a.py": "from pkg.a import A\n",
    "tests/test_b.py": "from pkg.b import B\n",
    "tests/test_data.py": "from pathlib import Path\nP = Path('x') / 'web' / 'assets' / 'rig.json'\n",
    "tests/test_cli.py": "import subprocess\nsubprocess.run(['python', '-m', 'pkg.tool'])\n",
    "tests/test_js.py": "import subprocess\nsubprocess.run(['node', 'tests/run.mjs'])\n",
    "tests/test_gone.py": "from pkg.gone import G\n",
    "tests/test_fx.py": "def test_it(thing):\n    assert thing\n",
    "tests/test_rules.py": "SELECTED_BY = ('*.md',)\n",
    "README.md": "x\n",
    ".gitignore": "web/assets/\n",
    "web/assets/rig.json": "{}\n",
}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for f, text in FILES.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(text)
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    monkeypatch.setattr(affected, "ROOT", tmp_path)
    monkeypatch.setattr(affected, "STAMP", tmp_path / ".pytest_cache" / "sp2-products.json")
    affected.files.cache_clear()
    yield tmp_path
    affected.files.cache_clear()


def pick(repo, depth=affected.DEPTH, extra=()):
    affected.files.cache_clear()
    return [t.removeprefix("tests/") for t in affected.select("HEAD", extra, depth)]


def test_depth_one_is_the_direct_importers(repo):
    (repo / "pkg/a.py").write_text("A = 2\n")
    assert pick(repo) == ["test_a.py"]
    assert pick(repo, depth=-1) == ["test_a.py", "test_b.py"]  # through pkg/b.py: distance 2


def test_a_named_build_product_and_a_module_run_by_name(repo):
    (repo / "pkg/tool.py").write_text("print(2)\n")
    assert pick(repo) == ["test_cli.py"]
    assert pick(repo, extra=["web/assets/rig.json"]) == ["test_cli.py", "test_data.py"]


def test_a_node_script_with_what_it_imports_is_one_step(repo):
    (repo / "web/lib.js").write_text("export const x = 2;\n")
    assert pick(repo) == ["test_js.py"]


def test_a_deleted_module_selects_its_importers(repo):
    (repo / "pkg/gone.py").unlink()
    assert pick(repo) == ["test_gone.py"]


def test_a_fixture_reads_for_the_test_that_takes_it(repo):
    (repo / "pkg/c.py").write_text("C = 2\n")
    assert pick(repo) == ["test_fx.py"]


def test_declared_globs_and_the_global_files(repo):
    (repo / "README.md").write_text("y\n")
    assert pick(repo) == ["test_rules.py"]
    (repo / "tests/conftest.py").write_text("\n")
    assert len(pick(repo)) == len([f for f in FILES if f.startswith("tests/test_")])


def test_heavy_is_what_the_process_imports(repo, monkeypatch):
    """A machine model through imports or a fixture's: the lane; a file only named (run by another
    process, read as text): not."""
    monkeypatch.setattr(affected, "HEAVY", {"pkg/a.py", "pkg/c.py", "pkg/tool.py"})
    assert affected.heavy(["tests/test_b.py"])  # pkg.b imports pkg.a
    assert affected.heavy(["tests/test_fx.py"])  # its fixture imports pkg.c
    assert not affected.heavy(["tests/test_cli.py", "tests/test_data.py"])  # -m pkg.tool: another process


def test_a_rebuilt_product_is_changed_until_a_passing_run_stamps_it(repo):
    assert affected.products_changed() == set()  # no record: taken as tested
    affected.stamp()
    assert affected.products_changed() == set()
    (repo / "web/assets/rig.json").write_text('{"a": 1}\n')
    assert affected.products_changed() == {"web/assets/rig.json"}
    assert pick(repo) == ["test_data.py"]
    affected.stamp()
    assert pick(repo) == []
    assert "?? .pytest_cache" not in subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True,
                                                    text=True).stdout  # the stamp is not a change
