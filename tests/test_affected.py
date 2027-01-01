"""source/affected.py on a scratch repo: which test files a change selects, at
which distance, through imports, named files, node scripts, fixtures, deleted
modules, declared globs and rebuilt build products."""

import subprocess
import sys

import pytest

from source import affected
from tests.test_depchange import PYPROJECT, lock

FILES = {
    "pkg/__init__.py": "",
    "pkg/a.py": "A = 1\n",
    "pkg/b.py": "from .a import A\nB = A\n",
    "pkg/c.py": "C = 1\n",
    "pkg/gone.py": "G = 1\n",
    "pkg/tool.py": "print(1)\n",
    "pkg/low.py": "L = 1\n",
    "pkg/mid.py": "from .low import L\nM = L\n",
    "pkg/top.py": "from .mid import M\nT = M\n",
    "web/lib.js": "export const x = 1;\n",
    "tests/run.mjs": "import { x } from '../web/lib.js';\nconsole.log(x);\n",
    "tests/conftest.py": "import pytest\n\n@pytest.fixture\ndef thing():\n    from pkg.c import C\n    return C\n",
    "tests/test_a.py": "from pkg.a import A\n",
    "tests/test_b.py": "from pkg.b import B\n",
    "tests/test_data.py": "from pathlib import Path\nP = Path('x') / 'web' / 'assets' / 'rig.json'\n",
    "tests/test_cli.py": "import subprocess\nsubprocess.run(['python', '-m', 'pkg.tool'])\n",
    "tests/test_top.py": "from pkg.top import T\n",
    "tests/test_light.py": "CODE = 'import sys\\nfrom pkg import top\\nprint(sys.modules)'\n",  # a child process that says what it imported
    "tests/test_js.py": "import subprocess\nsubprocess.run(['node', 'tests/run.mjs'])\n",
    "tests/test_gone.py": "from pkg.gone import G\n",
    "tests/test_fx.py": "def test_it(thing):\n    assert thing\n",
    "tests/test_rules.py": "SELECTED_BY = ('*.md',)\n",
    "README.md": "x\n",
    ".gitignore": "web/assets/\n",
    "web/assets/rig.json": "{}\n",
    "pyproject.toml": PYPROJECT,
    "uv.lock": lock({"numpy": "2.5.4", "fancylib": "1.0", "hwc": ("0.1.0", 'git = "https://example.com/hwc#aaa"')}),
    "pkg/user.py": "import fancylib\nU = 1\n",
    "tests/test_user.py": "from pkg.user import U\n",  # imports a module that imports it
    "tests/test_fancy.py": "import fancylib\n",
    "tests/test_hwc.py": "import hwc\n",
    "tests/test_viewer.py": "SELECTED_BY = ('hwc-dependency',)\n",
}


def forget():
    affected.files.cache_clear()
    affected.reaches.cache_clear()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for f, text in FILES.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(text)
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    monkeypatch.setattr(affected, "ROOT", tmp_path)
    monkeypatch.setattr(affected, "STAMP", tmp_path / ".pytest_cache" / "sp2-products.json")
    forget()
    yield tmp_path
    forget()


def pick(repo, depth=affected.DEPTH, extra=()):
    forget()
    return [t.removeprefix("tests/") for t in affected.select("HEAD", extra, depth)]


def test_a_process_reads_the_tests_once_for_all_the_diffs_it_asks_about(repo, monkeypatch):
    """12-25: what is left of a branch after a rebase took 34 s on a busy Mac, one reading for each commit that had a verdict. Mutant: the first
    diff's answer given to the second."""
    read, deps = [], affected.deps
    monkeypatch.setattr(affected, "deps", lambda t, *how: read.append(t) or deps(t, *how))
    picked = [affected.select("HEAD", [f]) for f in ("README.md", "pkg/user.py")]
    assert picked == [["tests/test_rules.py"], ["tests/test_user.py"]]
    assert sorted(read) == affected.test_files()


def test_the_gate_reaches_the_importers_of_importers(repo):
    """The push gate's default depth (2) takes the test that imports a module which imports the changed one: a shared
    module's dependents run before the nightly. --depth 1 is the direct set alone."""
    (repo / "pkg/a.py").write_text("A = 2\n")
    assert affected.DEPTH == 2
    assert pick(repo) == ["test_a.py", "test_b.py"]  # test_b through pkg.b: distance 2
    assert pick(repo, depth=1) == ["test_a.py"]
    assert pick(repo, depth=-1) == ["test_a.py", "test_b.py"]


def test_a_test_that_asks_what_a_process_imported_is_one_step_from_all_of_it(repo):
    """Mutants: its distance counted as any test's (3 here); the import lines of a program in a string not read."""
    (repo / "pkg/low.py").write_text("import numpy\nL = 1\n")
    assert pick(repo) == pick(repo, depth=1) == ["test_light.py"]
    assert pick(repo, depth=-1) == ["test_light.py", "test_top.py"]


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


def test_a_fixture_named_in_a_string_is_taken_and_a_docstring_reads_nothing(repo):
    """Mutants: the parameters alone taken for fixture names; prose taken for a file name."""
    named = "'README.md'\nimport pytest\npytestmark = pytest.mark.usefixtures('thing')\n"
    (repo / "tests/test_named.py").write_text(named)
    reached = affected.reaches(frozenset())["tests/test_named.py"][0]
    assert reached == {"tests/test_named.py": 0, "pkg:pytest": 0, "pkg/c.py": 1}


def test_a_fixture_reads_for_the_test_that_takes_it(repo):
    (repo / "pkg/c.py").write_text("C = 2\n")
    assert pick(repo) == ["test_fx.py"]


def test_declared_globs_and_the_global_files(repo):
    (repo / "README.md").write_text("y\n")
    assert pick(repo) == ["test_rules.py"]
    (repo / "tests/conftest.py").write_text("\n")
    assert len(pick(repo)) == len([f for f in FILES if f.startswith("tests/test_")])


CONF = FILES["tests/conftest.py"]


def test_a_conftest_fixture_change_selects_its_takers_alone(repo):
    """source/conftestdiff.py: a fixture's body (or a helper it calls) reaches the tests that take it; a hook, an autouse fixture
    or module-level code reaches every test; formatting does not count; named as a path (the nightly whole suite), every test."""
    every = len([f for f in FILES if f.startswith("tests/test_")])
    conf = repo / "tests/conftest.py"
    conf.write_text(CONF.replace("return C", "return C + 1"))
    assert pick(repo) == ["test_fx.py"]
    conf.write_text(CONF + "\ndef helper():\n    return 2\n")  # a new helper nothing calls: no test
    assert pick(repo) == []
    conf.write_text(CONF.replace("    return C", "    return C * helper()") + "\ndef helper():\n    return 2\n")
    assert pick(repo) == ["test_fx.py"]  # (the fixture changed with its helper)
    conf.write_text(CONF.replace("\n\n@pytest", "\n\n\n# a comment\n@pytest"))
    assert pick(repo) == []
    conf.write_text(CONF + "\ndef pytest_configure(config):\n    pass\n")
    assert len(pick(repo)) == every
    conf.write_text(CONF + "\n@pytest.fixture(autouse=True)\ndef everywhere():\n    yield\n")
    assert len(pick(repo)) == every
    conf.write_text("import os\n" + CONF)
    assert len(pick(repo)) == every
    conf.write_text(CONF)
    assert len(pick(repo, extra=["tests/conftest.py"])) == every


def test_heavy_is_what_the_process_imports(repo, monkeypatch):
    """A machine model through imports or a fixture's: the lane; a file only named (run by another
    process, read as text): not."""
    monkeypatch.setattr(affected, "HEAVY", {"pkg/a.py", "pkg/c.py", "pkg/tool.py"})
    assert affected.heavy(["tests/test_b.py"])  # pkg.b imports pkg.a
    assert affected.heavy(["tests/test_fx.py"])  # its fixture imports a C file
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
    assert (
        "?? .pytest_cache"
        not in subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True, text=True).stdout
    )  # the stamp is not a change


def test_a_dependency_that_changed_selects_the_tests_that_import_it_and_the_ones_importing_its_users(repo):
    lockfile = (repo / "uv.lock").read_text()
    (repo / "uv.lock").write_text(lockfile.replace('version = "1.0"', 'version = "1.1"'))  # fancylib only
    assert pick(repo) == ["test_fancy.py", "test_user.py"]  # (test_user: its module pkg.user is what changed)
    (repo / "uv.lock").write_text(lockfile.replace("2.5.4", "2.6.0"))  # numpy: nothing here imports it
    assert pick(repo) == []


def test_a_change_to_hwc_alone_selects_the_tests_that_import_it_or_run_web_code(repo):
    (repo / "uv.lock").write_text((repo / "uv.lock").read_text().replace("#aaa", "#bbb"))
    assert pick(repo) == [
        "test_hwc.py",
        "test_js.py",
        "test_viewer.py",
    ]  # test_js runs a node script that imports the web lib module under web/


def test_lint_settings_select_the_smoke_set_and_pytests_own_settings_every_test(repo, monkeypatch):
    monkeypatch.setattr(affected, "SMOKE", ("tests/test_rules.py",))
    (repo / "pyproject.toml").write_text(PYPROJECT.replace('"E9", "F"', '"E9", "F", "B"'))
    assert pick(repo) == ["test_rules.py"]
    (repo / "pyproject.toml").write_text(PYPROJECT.replace("not slow", "slow"))
    assert len(pick(repo)) == len([f for f in FILES if f.startswith("tests/test_")])


MACHINE = {
    "deploy/rtcore-inputs.txt": "# the build reads\nrust-toolchain.toml\nfirmware/g474/core/fw_cfg.h\n",
    "rust-toolchain.toml": "\n",
    "rtcore/crates/sp2-core/src/lib.rs": "\n",
    "rtcore/crates/sp2-core/tests/tube.rs": "\n",
    "firmware/g474/core/fw_cfg.h": "\n",
    "firmware/g474/core/fw_reads.c": "\n",
    "firmware/g474/machines/stewart/machine.h": "\n",
    "firmware/g474/test/ut_reads.c": "\n",
    "firmware/g474/src/main.c": "\n",
    "host/emu/lib.py": "\n",
    "tests/emufix.py": "\n",
    "tests/box.py": "from tests.emufix import *\n",
    "tests/test_opens.py": "from tests.emufix import *\n",
    "tests/test_opens_through_a_box.py": "from tests.box import *\n",
    "tests/test_core.py": "from host.emu import lib\n",
}
OPENS = ["test_opens.py", "test_opens_through_a_box.py"]


@pytest.mark.parametrize(
    "source, picked",
    [
        ("rtcore/crates/sp2-core/src/lib.rs", OPENS),
        ("rust-toolchain.toml", OPENS),  # (outside rtcore/, on the build's own list)
        ("deploy/rtcore-inputs.txt", OPENS),
        ("firmware/g474/core/fw_reads.c", ["test_core.py", *OPENS]),
        ("firmware/g474/core/fw_cfg.h", ["test_core.py", *OPENS]),  # (both builds read it)
        ("rtcore/crates/sp2-core/tests/tube.rs", []),  # (in no binary)
        ("firmware/g474/machines/stewart/machine.h", ["test_core.py", *OPENS]),
        ("firmware/g474/test/ut_reads.c", []),
        ("firmware/g474/src/main.c", []),  # (the board's HAL: no emulated machine runs it)
    ],
)
def test_a_change_to_the_daemon_or_the_c_core_selects_the_tests_that_run_it(repo, source, picked):
    """#1925: no import or string leads from a test to the Rust or the C that its emulated machine is built from, so a changed daemon was shipped, and
    called green (source/cloudgreen.py), without the tests that run it. Changed and deleted alike."""
    for f, text in MACHINE.items():
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text(text)
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "machine")
    (repo / source).write_text("changed\n" + MACHINE[source])
    assert pick(repo) == sorted(picked)
    (repo / source).unlink()
    assert pick(repo) == sorted(picked)


def test_the_modules_a_build_is_run_through_are_there():
    """One that moved or was renamed would take its tests out of the selection unseen."""
    for made_of, through in affected.BUILDS.values():
        assert [f for f in through if not (affected.ROOT / f).is_file()] == []
        assert any(made_of.fullmatch(f) for f in affected.files())


def test_the_c_unit_tests_run_when_the_g474_firmware_changes(repo):
    """source/affected.py c_units: a file under firmware/g474 (added, changed or deleted) runs `make -C firmware/g474 test`;
    other changes do not; a named tests/conftest.py (the nightly whole suite) does."""
    assert not affected.c_units("HEAD")
    (repo / "README.md").write_text("y\n")
    assert not affected.c_units("HEAD")
    (repo / "firmware/g474/core").mkdir(parents=True)
    (repo / "firmware/g474/core/fw_admit.c").write_text("x\n")
    assert affected.c_units("HEAD")
    assert affected.c_units("HEAD", ["tests/conftest.py"])
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "firmware")
    assert not affected.c_units("HEAD")
    (repo / "firmware/g474/core/fw_admit.c").unlink()
    assert affected.c_units("HEAD")  # a deletion counts


def run_c_units(*args: str) -> int:
    """The CLI's exit code, from the real checkout's history (fixed commits: c5c74051 changed firmware/g474)."""
    return subprocess.run(
        [sys.executable, "-m", "source.affected", "--c-units", *args], cwd=affected.ROOT, capture_output=True, text=True
    ).returncode


def test_c_units_cli_exit_codes_are_selected_not_selected_and_error() -> None:
    """0: a firmware/g474 change in the range (selected); 1: none (not selected); 2: the range does not resolve (an error,
    which tools/test-changed.sh fails on; 1 would read as a skip)."""
    assert run_c_units("c5c74051^..c5c74051") == 0
    assert run_c_units("HEAD..HEAD") == 1
    assert run_c_units("no-such-ref-d58..HEAD") == 2


def run_heavy(*args: str) -> int:
    """The CLI's exit code for `--heavy` on these test files (paths from the checkout's root)."""
    return subprocess.run(
        [sys.executable, "-m", "source.affected", "--heavy", *args], cwd=affected.ROOT, capture_output=True, text=True
    ).returncode


def test_heavy_cli_exit_codes_are_heavy_light_and_error() -> None:
    """0: a test file loads a machine model (the lane); 1: none does; 2: the selection cannot be read (a missing file). The gate
    takes 1 as light and fails on 2: an unreadable file is never taken as a file that needs no stale check."""
    assert run_heavy("tests/test_affected.py") == 1
    assert run_heavy("tests/no_such_test_file_for_heavy.py") == 2


def test_a_web_control_change_selects_a_test_that_declares_it(repo):
    """The page's frame reads (tests/test_page_contract.py) are checked over web/control; a change there alone must select it:
    the scan reads no module it imports, so only the declared glob reaches it."""
    (repo / "tests/test_page_contract.py").write_text("SELECTED_BY = ('web/control/*.js',)\n")
    (repo / "web/control/panels").mkdir(parents=True)
    (repo / "web/control/panels/camera.js").write_text("export const c = 1;\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "scan"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "web/control/panels/camera.js").write_text("export const c = 2;\n")
    assert pick(repo) == ["test_page_contract.py"]


def test_the_page_contract_declares_the_control_page_scripts():
    """Guard: removing the declaration would drop the control page's frame-read check from the push gate (#188 era: a dead read
    of host.rules passed every gate for two days)."""
    import ast
    import fnmatch

    tree = ast.parse((affected.ROOT / "tests/test_page_contract.py").read_text())
    assert any(fnmatch.fnmatch("web/control/panels/camera.js", g) for g in affected.declared(tree))
