"""A checkout that builds the rtcore daemon with deploy/build-rtcore.sh and a fake cargo. Used by tests/test_rtcore_contract.py and
tests/test_rtcore_stamp.py."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from core import paths

ROOT = Path(__file__).resolve().parent.parent
FAKE_CARGO = "#!/bin/sh\nmkdir -p rtcore/target/release && printf daemon > rtcore/target/release/sp2-daemon\n"


def commit(repo: Path, message: str, *files: str) -> None:
    git = ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid"]
    subprocess.run([*git, "add", *(files or ("-A",))], check=True)
    subprocess.run([*git, "commit", "-q", "-m", message], check=True)


def build_inputs() -> list[str]:
    """The files outside rtcore/ the daemon's build reads (deploy/rtcore-inputs.txt): the one list behind the key, the dirty check, lint's Rust stage."""
    lines = (ROOT / "deploy" / "rtcore-inputs.txt").read_text().splitlines()
    return [x for x in lines if x and not x.startswith("#")]


def fixture_repo(monkeypatch: pytest.MonkeyPatch, tmp: Path) -> Path:
    """A committed checkout with build-rtcore.sh, rtcore/ and rust-toolchain.toml, and a fake cargo on PATH
    that writes the release daemon. HOME is empty, so the script's ~/.cargo/bin cannot shadow the fake."""
    repo = tmp / "repo"
    for src in ("deploy/build-rtcore.sh", "deploy/rtcore-inputs.txt", "tools/rust_toolchain_check.sh"):
        (repo / src).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / src, repo / src)
    (repo / "rtcore").mkdir()
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n")
    (repo / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "1.100.1"\n')
    for name in build_inputs():  # every file of the build's input list, as the checkout has it
        if name != "rust-toolchain.toml":
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text("#define FW_ACCEL_LIM 5000.0\n")
    (repo / ".gitignore").write_text(
        "rtcore/target/\n"
    )  # as the checkout ignores its build output: a second build must not see a dirty rtcore/
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    commit(repo, "fixture")
    cargo = tmp / "fake-bin" / "cargo"
    cargo.parent.mkdir()
    cargo.write_text(FAKE_CARGO)
    cargo.chmod(0o755)
    monkeypatch.setattr(paths, "ROOT", repo)
    monkeypatch.setenv("PATH", f"{cargo.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp / "home"))
    monkeypatch.setenv("SP2_RTCORE_CACHE", str(tmp / "status-cache"))  # the status reads an empty cache
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    return repo


def build(repo: Path, tmp: Path) -> None:
    """Build the daemon as a checkout does; its cache is tmp/built, which the status does not read."""
    env = {**os.environ, "SP2_RTCORE_CACHE": str(tmp / "built")}
    subprocess.run(["sh", str(repo / "deploy" / "build-rtcore.sh")], cwd=repo, env=env, check=True, capture_output=True)


def head_key(repo: Path) -> str:
    out = subprocess.run(
        ["sh", str(repo / "deploy" / "build-rtcore.sh"), "--hash"], cwd=repo, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
