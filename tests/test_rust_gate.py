"""tools/rust_gate.sh (#1315): the one Rust gate that lint and the jobdesk task rust-lint run. It finds cargo the way lint does,
never skips (#1283), and runs the same two cargo commands in order. The cargo here is a fake that logs its arguments."""

import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "tools" / "rust_gate.sh"
COMMANDS = [
    "fmt --manifest-path rtcore/Cargo.toml --all -- --check rtcore/machines/*/*/mod.rs",
    "clippy --locked --manifest-path rtcore/Cargo.toml --all-targets -- -D warnings",
    "gimbal clippy --locked --manifest-path rtcore/Cargo.toml --all-targets -- -D warnings",
]


@pytest.fixture
def repo(tmp_path):
    """The two scripts the gate runs from the repo root, and the toolchain pin its failure message names."""
    (tmp_path / "tools").mkdir()
    for name in ("rust_gate.sh", "rust_toolchain_check.sh"):
        shutil.copy(ROOT / "tools" / name, tmp_path / "tools" / name)
    (tmp_path / "tools" / "core-link.sh").write_text(
        ""
    )  # (the fake cargo compiles nothing: there is no source to link)
    (tmp_path / "rust-toolchain.toml").write_text(
        '[toolchain]\nchannel = "1.100.1"\ncomponents = ["rustfmt", "clippy"]\n'
    )
    return tmp_path


def _tools(tmp_path: Path) -> str:
    """A PATH holding the shell tools the gate uses and nothing else, so the host's own cargo cannot be found."""
    bin_dir = tmp_path / "sysbin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("sh", "sed", "dirname"):
        target = shutil.which(name)
        assert target is not None, f"{name} is needed by the gate"
        if not (bin_dir / name).exists():
            (bin_dir / name).symlink_to(target)
    return str(bin_dir)


def _fake_cargo(bin_dir: Path, log: Path, fail_on: str = "") -> None:
    """A cargo that appends its arguments to log, and exits 3 when its subcommand is fail_on."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    cargo = bin_dir / "cargo"
    cargo.write_text(
        f'#!/bin/sh\necho "${{RTCORE_MACHINE:+$RTCORE_MACHINE }}$@" >> "{log}"\n[ "$1" = "{fail_on}" ] && exit 3\nexit 0\n'
    )
    cargo.chmod(0o755)


def _run(repo: Path, path: str, home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/sh", "tools/rust_gate.sh"],
        cwd=repo,
        env={"PATH": path, "HOME": str(home)},
        capture_output=True,
        text=True,
    )


def test_without_cargo_the_gate_fails_before_any_cargo_command_and_names_the_fix(repo, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    res = _run(repo, _tools(tmp_path), home)
    assert res.returncode == 1, "a node without cargo must fail the Rust gate, not skip it"
    assert "rustup toolchain install 1.100.1" in res.stderr


def test_the_gate_runs_fmt_and_each_machines_clippy_in_order_with_the_cargo_it_found(repo, tmp_path):
    log = tmp_path / "cargo.log"
    bin_dir = tmp_path / "bin"
    _fake_cargo(bin_dir, log)
    res = _run(repo, f"{bin_dir}:{_tools(tmp_path)}", tmp_path / "home")
    assert res.returncode == 0, res.stderr
    assert log.read_text().splitlines() == COMMANDS


def test_cargo_only_in_cargo_home_is_found_and_its_directory_is_put_first_on_the_path(repo, tmp_path):
    home = tmp_path / "home"
    log = tmp_path / "cargo.log"
    _fake_cargo(home / ".cargo" / "bin", log)
    res = _run(repo, _tools(tmp_path), home)
    assert res.returncode == 0, res.stderr
    assert log.read_text().splitlines() == COMMANDS


def test_a_failing_fmt_stops_the_gate_before_clippy(repo, tmp_path):
    log = tmp_path / "cargo.log"
    _fake_cargo(tmp_path / "bin", log, fail_on="fmt")
    res = _run(repo, f"{tmp_path / 'bin'}:{_tools(tmp_path)}", tmp_path / "home")
    assert res.returncode == 3
    assert log.read_text().splitlines() == COMMANDS[:1]


def test_lint_runs_the_gate_script_for_its_rust_stage_and_carries_no_copy_of_its_commands():
    text = (ROOT / "tools" / "lint.sh").read_text(encoding="utf-8")
    assert "step rust sh tools/rust_gate.sh" in text
    assert "cargo fmt" not in text and "cargo clippy" not in text


def test_the_rust_lint_task_is_the_gate_script():
    """#1315: the jobdesk task rust-lint runs the one gate script, not its own copy of the cargo commands."""
    task = tomllib.loads((ROOT / ".jobdesk.toml").read_text(encoding="utf-8"))["task"]["rust-lint"]
    assert task["cmd"] == "sh tools/rust_gate.sh"
