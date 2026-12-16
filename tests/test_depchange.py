"""source/depchange.py on synthetic pyproject.toml / uv.lock pairs: which packages changed, which import names and files
that touches, and which settings select nothing, a smoke set, or every test."""

from collections.abc import Mapping

import pytest

from source import depchange
from source.depchange import impact

PYPROJECT = """[project]
name = "x"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = ["numpy>=2", "scipy>=1.18"]

[dependency-groups]
dev = ["pytest>=9"]

[tool.pytest.ini_options]
addopts = "-m 'not slow'"
markers = ["slow: a slow one"]

[tool.ruff.lint]
select = ["E9", "F"]
"""


def lock(
    pkgs: Mapping[str, str | tuple[str, str]] | None = None, head: str = 'requires-python = ">=3.13"', revision: int = 3
) -> str:
    """A uv.lock: the project's own entry and `pkgs` {name: version | (version, source table)}."""
    out = [
        f"version = 1\nrevision = {revision}\n{head}\n",
        '[[package]]\nname = "x"\nversion = "0.1.0"\nsource = { virtual = "." }\n',
    ]
    for name, v in (pkgs or {}).items():
        version, src = (v, 'registry = "https://pypi.org/simple"') if isinstance(v, str) else v
        out.append(f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ {src} }}\n')
    return "\n".join(out)


BASE_PKGS = {"numpy": "2.5.4", "scipy": "1.18.1", "pytest": "9.1.1"}
BASE = {"pyproject.toml": PYPROJECT, "uv.lock": lock(BASE_PKGS)}


def after(pyproject: str | None = None, uv_lock: str | None = None):
    return impact(BASE, {"pyproject.toml": pyproject or PYPROJECT, "uv.lock": uv_lock or BASE["uv.lock"]})


def test_an_unchanged_pair_is_nothing():
    got = after()
    assert not got.everything and not got.smoke and not got.packages and got.touched({"a.py"}) == set()


def test_a_package_added_to_the_lock_is_that_package_and_its_import_name():
    got = after(uv_lock=lock({**BASE_PKGS, "opencv-python-headless": "5.0.0.93"}))
    assert got.packages == {"opencv-python-headless"} and not got.everything and not got.smoke
    assert "pkg:cv2" in got.touched(set())  # the distribution is not the import name


def test_a_version_bump_and_a_removal_are_changes_the_project_itself_is_not():
    got = after(uv_lock=lock({"numpy": "2.6.0", "scipy": "1.18.1"}))  # numpy moved, pytest gone
    assert got.packages == {"numpy", "pytest"}
    assert depchange.lock_packages(lock({"numpy": "1"}))[0].keys() == {"numpy"}  # no entry for the virtual root


def test_a_name_is_normalized_and_the_installed_distributions_name_their_imports():
    assert depchange.norm("Opencv_Python.Headless") == "opencv-python-headless"
    assert "OCP" in depchange.import_names("cadquery-ocp-novtk")
    assert "stable_baselines3" in depchange.import_names(
        "stable-baselines3"
    )  # the name itself, when nothing says otherwise


def test_a_source_pin_that_moves_is_a_change_though_the_version_did_not():
    git = lambda rev: ("0.1.0", f'git = "https://example.com/hwc?rev={rev}#{rev}"')
    one = {"pyproject.toml": PYPROJECT, "uv.lock": lock({"numpy": "2.5.4", "hwc": git("aaa")})}
    two = {"pyproject.toml": PYPROJECT, "uv.lock": lock({"numpy": "2.5.4", "hwc": git("bbb")})}
    got = impact(one, two)
    assert got.packages == {"hwc"} and not got.everything
    assert got.touched({"web/main.js", "web/viewer.html", "web/assets/rig.json", "host/x.js"}) == {
        "pkg:hwc",
        "hwc-dependency",
        "web/main.js",
        "web/viewer.html",
    }  # what hwc shapes with no import of it; build products are not code


def test_a_lock_header_change_is_every_test_a_format_revision_is_not():
    assert after(uv_lock=lock(BASE_PKGS, head='requires-python = ">=3.14"')).everything
    assert after(uv_lock=lock(BASE_PKGS, revision=4)).packages == frozenset()
    assert not after(uv_lock=lock(BASE_PKGS, revision=4)).everything


def test_lint_settings_are_the_smoke_set_only():
    got = after(pyproject=PYPROJECT.replace('"E9", "F"', '"E9", "F", "B"'))
    assert got.smoke and not got.everything and not got.packages
    got = after(pyproject=PYPROJECT.replace('version = "0.1.0"', 'version = "0.2.0"'))
    assert got.smoke and not got.everything


@pytest.mark.parametrize(
    "old, new",
    [
        ("addopts = \"-m 'not slow'\"", 'addopts = "-m slow"'),
        ('markers = ["slow: a slow one"]', 'markers = ["slow: a slow one", "gpu: another"]'),
        ('requires-python = ">=3.13"', 'requires-python = ">=3.14"'),
        ("[dependency-groups]", "[tool.uv]\ndefault-groups = ['dev']\n\n[dependency-groups]"),
        ("[tool.ruff.lint]", "[tool.something.new]\nx = 1\n\n[tool.ruff.lint]"),  # a section nothing here knows
    ],
)
def test_pytests_own_settings_requires_python_and_the_unknown_are_every_test(old, new):
    assert after(pyproject=PYPROJECT.replace(old, new)).everything


def test_a_requirement_changed_in_pyproject_names_its_package():
    got = after(pyproject=PYPROJECT.replace('"numpy>=2"', '"numpy>=2.5", "opencv-python-headless>=5"'))
    assert got.packages == {"numpy", "opencv-python-headless"} and not got.everything and not got.smoke
    got = after(pyproject=PYPROJECT.replace('dev = ["pytest>=9"]', 'dev = ["pytest>=9", "vulture>=2"]'))
    assert got.packages == {"vulture"}
    pinned = PYPROJECT + '\n[tool.uv.sources]\nhwc = { git = "https://example.com/hwc", rev = "abc" }\n'
    got = impact({**BASE, "pyproject.toml": pinned}, {**BASE, "pyproject.toml": pinned.replace("abc", "def")})
    assert got.packages == {"hwc"} and not got.everything  # a rev pin bump: hwc, nothing else


def test_a_file_added_or_removed_is_every_test():
    assert impact({"pyproject.toml": PYPROJECT, "uv.lock": None}, BASE).everything
    assert impact(BASE, {"pyproject.toml": None, "uv.lock": BASE["uv.lock"]}).everything
