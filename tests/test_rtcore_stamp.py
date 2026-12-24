"""#1383 round 5, rule 2: deploy/build-rtcore.sh stamps every binary it writes, in the cache and on felix (--ship), so the reader knows what it
was built from."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from host.rtclient import env as rtenv
from tests.rtcore_box import build, fixture_repo, head_key, sha256


def _key_of(repo: Path, binary: Path) -> str:
    out = subprocess.run(
        ["sh", str(repo / "deploy" / "build-rtcore.sh"), "--key-of", str(binary)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def test_a_cache_write_stamps_the_cached_binary_beside_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = fixture_repo(monkeypatch, tmp_path)
    build(repo, tmp_path)
    key = head_key(repo)
    cached = tmp_path / "built" / f"sp2-daemon-{key}"
    assert (tmp_path / "built" / f"sp2-daemon-{key}.stamp").read_text() == f"{key} {sha256(cached)}\n"
    assert _key_of(repo, cached) == key  # `--key-of` reads the cache's stamp as it reads the local build's


def test_an_env_daemon_that_is_a_cache_write_is_current_by_its_stamp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = fixture_repo(monkeypatch, tmp_path)
    build(repo, tmp_path)
    key = head_key(repo)
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "built" / f"sp2-daemon-{key}"))
    b = rtenv.binary()
    assert (b.source, b.key, b.stale) == ("env", key, None)


def test_a_cached_binary_with_no_stamp_is_built_again_and_stamped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A cache entry written before the stamp existed has no proof of its bytes: the next build writes it again, with its stamp."""
    repo = fixture_repo(monkeypatch, tmp_path)
    build(repo, tmp_path)
    key = head_key(repo)
    cached = tmp_path / "built" / f"sp2-daemon-{key}"
    cached.with_name(cached.name + ".stamp").unlink()
    cached.write_bytes(b"a binary nobody can vouch for")
    build(repo, tmp_path)
    assert cached.read_bytes() == b"daemon" and _key_of(repo, cached) == key


def _ship_rig(monkeypatch: pytest.MonkeyPatch, tmp: Path) -> tuple[Path, dict[str, str]]:
    """A fixture checkout whose felix is this machine's own HOME: a fake ssh runs the remote command here, so what --ship sends lands in tmp/home.
    `uname` says that this is the arm64 Mac --ship asks for, on any host."""
    repo = fixture_repo(monkeypatch, tmp)
    (repo / "tools").mkdir(exist_ok=True)
    (repo / "tools" / "plat.sh").write_text(
        "ops_need() { :; }\nops_get() { echo felix-host; }\nplat_machine() { echo oscar; }\n"
    )
    stubs = {
        "ssh": '# ssh -o BatchMode=yes HOST COMMAND: the command runs here, with this HOME\nshift 3\nexec sh -c "$1"\n',
        "uname": 'case $1 in -s) echo Darwin ;; -m) echo "${FAKE_ARCH:-arm64}" ;; esac\n',
    }
    for name, does in stubs.items():
        (tmp / "fake-bin" / name).write_text(f"#!/bin/sh\n{does}")
        (tmp / "fake-bin" / name).chmod(0o755)
    (tmp / "home").mkdir(exist_ok=True)
    return repo, {**os.environ, "SP2_RTCORE_CACHE": str(tmp / "built")}


def test_ship_stamps_the_binary_it_sends_so_felix_s_env_source_judges_it_current(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo, env = _ship_rig(monkeypatch, tmp_path)
    shipped_ok = subprocess.run(
        ["sh", str(repo / "deploy" / "build-rtcore.sh"), "--ship"], cwd=repo, env=env, capture_output=True
    )
    assert shipped_ok.returncode == 0
    key = head_key(repo)
    shipped = tmp_path / "home" / ".cache" / "sp2-rtcore" / f"sp2-daemon-{key}"
    assert (shipped.with_name(shipped.name + ".stamp")).read_text() == f"{key} {sha256(shipped)}\n"
    monkeypatch.setenv("SP2_DAEMON_BIN", str(shipped))
    b = rtenv.binary()
    assert (b.source, b.key, b.stale) == ("env", key, None)


def test_ship_sends_nothing_from_a_mac_of_another_kind(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo, env = _ship_rig(monkeypatch, tmp_path)
    script = str(repo / "deploy" / "build-rtcore.sh")
    r = subprocess.run(["sh", script, "--ship"], cwd=repo, env=env | {"FAKE_ARCH": "x86_64"}, capture_output=True)
    assert r.returncode == 2 and b"requires Darwin/arm64 host (got Darwin/x86_64)" in r.stderr
    assert not (tmp_path / "home" / ".cache").exists()


def test_ship_sends_a_binary_whose_cache_stamp_was_wrong_only_after_writing_it_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo, env = _ship_rig(monkeypatch, tmp_path)
    script = str(repo / "deploy" / "build-rtcore.sh")
    subprocess.run(["sh", script], cwd=repo, env=env, check=True, capture_output=True)
    key = head_key(repo)
    (tmp_path / "built" / f"sp2-daemon-{key}.stamp").write_text(f"{key} {'0' * 64}\n")  # a stamp for other bytes
    assert subprocess.run(["sh", script, "--ship"], cwd=repo, env=env, capture_output=True).returncode == 0
    shipped = tmp_path / "home" / ".cache" / "sp2-rtcore" / f"sp2-daemon-{key}"
    assert _key_of(repo, shipped) == key  # what arrived is vouched for by what arrived with it
