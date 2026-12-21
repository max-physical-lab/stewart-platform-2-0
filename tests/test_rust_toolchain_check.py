"""tools/rust_toolchain_check.sh and lint.sh (#1283): the Rust gate fails, with its fix, when rtcore/ is linted without cargo. It never skips."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "tools" / "rust_toolchain_check.sh"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "rust-toolchain.toml").write_text(
        '[toolchain]\nchannel = "1.100.1"\ncomponents = ["rustfmt", "clippy"]\n'
    )
    return tmp_path


def _only_sed(tmp_path: Path) -> Path:
    """A PATH holding sed and nothing else: the host's own cargo, if any, cannot be found."""
    bin_dir = tmp_path / "sysbin"
    bin_dir.mkdir(exist_ok=True)
    sed = shutil.which("sed")
    assert sed is not None, "sed is needed by the check"
    if not (bin_dir / "sed").exists():
        (bin_dir / "sed").symlink_to(sed)
    return bin_dir


def _check(repo: Path, path: str, home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/sh", str(CHECK)], cwd=repo, env={"PATH": path, "HOME": str(home)}, capture_output=True, text=True
    )


def test_without_cargo_the_gate_fails_and_names_the_fix(repo, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    res = _check(repo, str(_only_sed(tmp_path)), home)
    assert res.returncode == 1, "a node without cargo must fail the Rust gate, not skip it"
    assert "rustup toolchain install 1.100.1" in res.stderr


def test_a_caller_names_what_cannot_run(repo, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    res = subprocess.run(
        ["/bin/sh", str(CHECK), "build-rtcore: cargo is not installed on this node, so sp2-daemon cannot be built"],
        cwd=repo,
        env={"PATH": str(_only_sed(tmp_path)), "HOME": str(home)},
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1
    assert "sp2-daemon cannot be built" in res.stderr
    assert "rustup toolchain install 1.100.1" in res.stderr


def test_cargo_on_the_path_passes_silently(repo, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cargo = bin_dir / "cargo"
    cargo.write_text("#!/bin/sh\nexit 0\n")
    cargo.chmod(0o755)
    res = _check(repo, f"{bin_dir}:{_only_sed(tmp_path)}", tmp_path / "home")
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")


def test_cargo_in_cargo_home_passes(repo, tmp_path):
    home = tmp_path / "home"
    (home / ".cargo" / "bin").mkdir(parents=True)
    cargo = home / ".cargo" / "bin" / "cargo"
    cargo.write_text("#!/bin/sh\nexit 0\n")
    cargo.chmod(0o755)
    assert _check(repo, str(_only_sed(tmp_path)), home).returncode == 0


def test_lint_no_longer_skips_the_rust_gate():
    text = (ROOT / "tools" / "lint.sh").read_text(encoding="utf-8")
    assert "rust skipped" not in text
    assert "rust_toolchain_check.sh" in text


def test_every_script_the_fix_names_exists_in_the_repo(repo, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    res = _check(repo, str(_only_sed(tmp_path)), home)
    named = re.findall(r"\b(?:sh|bash) ((?:deploy|tools)/\S+\.sh)", res.stderr)
    for path in named:
        assert (ROOT / path).is_file(), f"the fix names {path}, which is not in the repo: a dead fix (#1300)"
