"""tools/core-link.sh: firmware/g474/core and rtcore/hwc link only to the hwc that uv.lock pins, and never over a folder."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from core import paths

PIN = "1" * 40


def _checkout(tmp_path: Path, installed: str) -> tuple[Path, Path]:
    """A checkout pinning PIN, and an environment holding hwc at the commit `installed`."""
    repo, venv = tmp_path / "repo", tmp_path / "venv"
    (repo / "tools").mkdir(parents=True)
    (repo / "firmware" / "g474").mkdir(parents=True)
    shutil.copy(paths.ROOT / "tools" / "core-link.sh", repo / "tools")
    (repo / "uv.lock").write_text(
        f'source = {{ git = "https://github.com/max-physical-lab/hw-console?rev={PIN}#{PIN}" }}\n'
    )
    site = venv / "lib" / "python3.13" / "site-packages"
    (site / "hwc" / "motor" / "core").mkdir(parents=True)
    (site / "hwc" / "motor" / "core" / "fw_cfg.h").write_text("")
    (repo / "rtcore").mkdir()
    (site / "hwc" / "motor" / "rtcore" / "core").mkdir(parents=True)
    (site / "hwc" / "motor" / "rtcore" / "core" / "Cargo.toml").write_text("")
    (site / "hwc-1.dist-info").mkdir()
    (site / "hwc-1.dist-info" / "direct_url.json").write_text(f'{{"vcs_info":{{"commit_id":"{installed}"}}}}')
    return repo, venv


def _link(repo: Path, venv: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(venv)}
    return subprocess.run(["sh", str(repo / "tools" / "core-link.sh")], env=env, capture_output=True, text=True)


def test_the_pinned_core_is_linked(tmp_path: Path) -> None:
    repo, venv = _checkout(tmp_path, PIN)
    assert _link(repo, venv).returncode == 0
    assert (repo / "firmware" / "g474" / "core" / "fw_cfg.h").is_file()
    assert (repo / "rtcore" / "hwc" / "core" / "Cargo.toml").is_file()


@pytest.mark.parametrize("folder", [False, True])
def test_another_hwc_and_a_real_folder_are_refused(tmp_path: Path, folder: bool) -> None:
    repo, venv = _checkout(tmp_path, PIN if folder else "2" * 40)
    core = repo / "firmware" / "g474" / "core"
    if folder:
        core.mkdir()
    done = _link(repo, venv)
    assert done.returncode != 0
    assert ("it is a folder" if folder else "another hwc than uv.lock pins") in done.stderr
    assert not core.is_symlink() and not (core.is_dir() and list(core.iterdir()))
