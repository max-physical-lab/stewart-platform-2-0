"""#1285: a deploy never runs the frozen Python runner without a trace. env.sh marks a service that wants the Rust daemon but has none cached for
its commit's key (SP2_RTCORE_MISSING=<key>; an explicit SP2_RTCORE=0 is the only legacy route); the deploy's check refuses the marker
(host/tools/preflight.py daemon_problems); each hub reports the runner it uses (/api/deploy runner, /api/hubs runner)."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from core import paths
from host.link.calmodel import IDENTITY
from host.machine.absent import AbsentMachine
from host.rtclient import env as rtenv
from host.rtclient.machine import RtMachine
from host.served import realreport
from host.tools import hubs, preflight
from tests.allowance import allowed
from tests.rtstub import sp2_daemon_binary

ROOT = Path(__file__).resolve().parent.parent
ENV_SH = ROOT / "deploy" / "hooks" / "env.sh"
PROBE = '. "$ENV_SH"; printf "%s|%s\\n" "${SP2_RTCORE_MISSING-}" "${SP2_DAEMON_BIN-}"'


def _key() -> str:
    out = subprocess.run(
        ["sh", str(ROOT / "deploy" / "build-rtcore.sh"), "--hash"], capture_output=True, text=True, check=True, cwd=ROOT
    )
    return out.stdout.strip()


def _stamp(binary: Path, key: str) -> None:
    """The stamp build-rtcore.sh writes beside a binary: its key, and the sha256 of its bytes (#1383 rule 2)."""
    binary.with_name(binary.name + ".stamp").write_text(f"{key} {hashlib.sha256(binary.read_bytes()).hexdigest()}\n")


def _head_sha(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def _hook(tmp: Path, **knobs: str) -> tuple[str, str]:
    """(SP2_RTCORE_MISSING, SP2_DAEMON_BIN) as env.sh leaves them for a service whose env file sets `knobs`; the caller's SP2_* are dropped,
    as ops_service_env drops them, so only the test's knobs decide."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")}
    env |= {
        "HWC_ROOT": str(ROOT),
        "state": str(tmp),
        "svc": "sim",
        "ENV_SH": str(ENV_SH),
        "SP2_RTCORE_CACHE": str(tmp / "cache"),
    }
    env |= knobs
    out = subprocess.run(["sh", "-c", PROBE], env=env, capture_output=True, text=True, check=True).stdout.strip()
    missing, _, daemon = out.partition("|")
    return missing, daemon


def test_no_cached_daemon_marks_the_key_and_never_falls_back_silently(tmp_path: Path) -> None:
    missing, daemon = _hook(tmp_path)
    assert missing == _key(), (
        "a service that wants rtcore with no daemon for its key must be marked, not left on Python"
    )
    assert daemon == ""


def test_an_explicit_rtcore_on_with_no_daemon_is_marked_too(tmp_path: Path) -> None:
    missing, _ = _hook(tmp_path, SP2_RTCORE="1")
    assert missing == _key()


def test_an_explicit_zero_runs_python_on_purpose_and_is_not_marked(tmp_path: Path) -> None:
    missing, daemon = _hook(tmp_path, SP2_RTCORE="0")
    assert (missing, daemon) == ("", "")


def test_a_cached_daemon_for_the_key_is_used_and_not_marked(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    binary = cache / f"sp2-daemon-{_key()}"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    missing, daemon = _hook(tmp_path)
    assert (missing, daemon) == ("", str(binary))


def test_the_check_refuses_the_marker_with_the_command_that_clears_it() -> None:
    problems = preflight.daemon_problems({"SP2_RTCORE_MISSING": "abc123def456"})
    assert len(problems) == 1
    assert "abc123def456" in problems[0]
    assert "jobdesk deploy-build" in problems[0]
    assert "SP2_RTCORE=0" in problems[0], (
        "the explicit legacy route is named, so a refusal says how to run Python on purpose"
    )


def test_the_check_passes_without_the_marker() -> None:
    assert preflight.daemon_problems({}) == []
    assert preflight.daemon_problems({"SP2_RTCORE_MISSING": ""}) == []


def test_runner_is_python_when_rtcore_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SP2_RTCORE", "0")
    assert rtenv.runner("real") == ("python", None)


def test_runner_names_the_cached_daemon_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    binary = tmp_path / "sp2-daemon-abc123"
    binary.write_bytes(b"daemon")
    _stamp(binary, "abc123")  # the key is the stamp's, not the name's (rule 1)
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(binary))
    assert rtenv.runner("sim") == ("rtcore", "abc123")


def test_runner_says_missing_when_the_named_daemon_is_not_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "sp2-daemon-zzz"))
    # a daemon that is not there has no stamp to name its key (rule 1)
    assert rtenv.runner("sim") == ("rtcore-missing", None)


def test_each_hub_carries_the_runner_it_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = hubs.table()
    body = {"hubs": [{"name": r["name"], "up": i == 0} for i, r in enumerate(rows)]}

    async def machine_of(_session: object, origin: str) -> dict[str, str]:
        return {"runner": "rtcore", "daemon": "abc123"} if origin == rows[0]["origin"] else {}

    monkeypatch.setattr(hubs, "machine_of", machine_of)
    asyncio.run(hubs.with_runners(body))
    assert body["hubs"][0]["runner"] == "rtcore"
    assert body["hubs"][0]["daemon"] == "abc123"
    assert body["hubs"][1]["runner"] is None, "a hub that is down reports no runner"
    assert body["hubs"][1]["daemon"] is None


def test_an_explicit_zero_is_named_as_the_python_choice_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SP2_RTCORE", "0")
    reason = rtenv.runner_reason("real")
    assert "SP2_RTCORE=0" in reason
    assert "by choice" in reason


def test_status_shows_the_python_choice_with_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SP2_RTCORE", "0")
    out = realreport.runner_of(object(), emulated=False)
    assert out["runner"] == "python"
    assert out["daemon"] is None
    assert "SP2_RTCORE=0" in out["runner_why"]


def test_status_shows_the_daemon_key_when_the_rust_runner_drives_the_machine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    key = _key()
    binary = tmp_path / "sp2-daemon"
    binary.write_bytes(b"daemon")
    _stamp(binary, key)
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(binary))
    machine = RtMachine("/dev/null", IDENTITY, rtenv.binary())  # launched with the daemon that SP2_DAEMON_BIN names
    out = realreport.runner_of(machine, emulated=True)
    assert out == {
        "runner": "rtcore",
        "daemon": key,
        "daemon_source": "env",
        "daemon_stale": None,
        "daemon_sha": _head_sha(ROOT),
        "daemon_launch_key": key,
        "daemon_sha256": hashlib.sha256(b"daemon").hexdigest(),
        "runner_why": f"SP2_RTCORE=1: the Rust daemon; the daemon is SP2_DAEMON_BIN {binary} (key {key})",
    }


def test_explicit_daemon_bin_wins_over_the_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    cached = cache / f"sp2-daemon-{_key()}"
    cached.write_text("#!/bin/sh\n")
    cached.chmod(0o755)
    explicit = tmp_path / "explicit" / "sp2-daemon"
    monkeypatch.setenv("SP2_RTCORE_CACHE", str(cache))
    monkeypatch.setenv("SP2_DAEMON_BIN", str(explicit))
    assert rtenv.daemon_bin() == explicit


def test_cached_daemon_for_this_key_is_found_where_env_sh_finds_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    cached = cache / f"sp2-daemon-{_key()}"
    cached.write_text("#!/bin/sh\n")
    cached.chmod(0o755)
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.setenv("SP2_RTCORE_CACHE", str(cache))
    assert rtenv.daemon_bin() == cached
    _, daemon = _hook(tmp_path)  # env.sh resolves the same file from the same cache
    assert daemon == str(cached)


def test_daemon_bin_falls_back_to_the_local_build_and_names_the_cache_miss(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    cache = tmp_path / "status-cache"
    cache.mkdir()
    (cache / f"sp2-daemon-{_hash(repo)}").write_text("")  # present but not executable: not a cached daemon
    local = repo / "rtcore" / "target" / "release" / "sp2-daemon"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"daemon")  # a local build that nothing stamped
    assert rtenv.daemon_bin() == local
    b = rtenv.binary()
    assert (b.source, b.stale) == ("root", "stale (key unknown: no stamp names this build)")
    assert b.cache_miss == _hash(repo)  # not runnable: a named miss, not a silent fallback (rule 13)
    assert f"no runnable cached build for key {_hash(repo)}" in rtenv.runner_reason("real")


def test_daemon_bin_falls_through_when_the_lookup_has_no_script(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    monkeypatch.setattr(paths, "ROOT", tmp_path)  # a checkout without deploy/build-rtcore.sh
    debug = tmp_path / "rtcore" / "target" / "debug" / "sp2-daemon"
    debug.parent.mkdir(parents=True)
    debug.write_bytes(b"daemon")  # a local debug build that nothing stamped
    b = rtenv.binary()
    assert (b.source, b.path) == ("root", debug)
    assert b.stale == "stale (key unknown: HEAD's key could not be read)"
    reason = rtenv.runner_reason("real")
    assert "cached-daemon lookup failed (no " in reason
    assert "stale (key unknown: HEAD's key could not be read)" in reason


def test_a_lookup_that_runs_and_fails_names_its_cause(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "deploy").mkdir()
    shutil.copy(ROOT / "deploy" / "build-rtcore.sh", tmp_path / "deploy" / "build-rtcore.sh")
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "no-repository"))  # git finds no repository, wherever tmp_path is
    monkeypatch.setattr(paths, "ROOT", tmp_path)
    assert "cached-daemon lookup failed (build-rtcore: cannot resolve HEAD:rtcore)" in rtenv.runner_reason("real")


FAKE_CARGO = "#!/bin/sh\nmkdir -p rtcore/target/release && printf daemon > rtcore/target/release/sp2-daemon\n"


def _commit(repo: Path, message: str, *files: str) -> None:
    git = ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid"]
    subprocess.run([*git, "add", *(files or ("-A",))], check=True)
    subprocess.run([*git, "commit", "-q", "-m", message], check=True)


def _inputs() -> list[str]:
    """The files outside rtcore/ the daemon's build reads (deploy/rtcore-inputs.txt): the one list behind the key, the dirty check, lint's Rust stage."""
    lines = (ROOT / "deploy" / "rtcore-inputs.txt").read_text().splitlines()
    return [x for x in lines if x and not x.startswith("#")]


def _fixture_repo(monkeypatch: pytest.MonkeyPatch, tmp: Path) -> Path:
    """A committed checkout with build-rtcore.sh, rtcore/ and rust-toolchain.toml, and a fake cargo on PATH
    that writes the release daemon. HOME is empty, so the script's ~/.cargo/bin cannot shadow the fake."""
    repo = tmp / "repo"
    (repo / "deploy").mkdir(parents=True)
    shutil.copy(ROOT / "deploy" / "build-rtcore.sh", repo / "deploy" / "build-rtcore.sh")
    shutil.copy(ROOT / "deploy" / "rtcore-inputs.txt", repo / "deploy" / "rtcore-inputs.txt")
    (repo / "rtcore").mkdir()
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n")
    (repo / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "1.100.1"\n')
    for name in _inputs():  # every file of the build's input list, as the checkout has it
        if name != "rust-toolchain.toml":
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text("#define FW_ACCEL_LIM 5000.0\n")
    (repo / ".gitignore").write_text(
        "rtcore/target/\n"
    )  # as the checkout ignores its build output: a second build must not see a dirty rtcore/
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    _commit(repo, "fixture")
    cargo = tmp / "fake-bin" / "cargo"
    cargo.parent.mkdir()
    cargo.write_text(FAKE_CARGO)
    cargo.chmod(0o755)
    monkeypatch.setattr(paths, "ROOT", repo)
    monkeypatch.setenv("PATH", f"{cargo.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp / "home"))
    monkeypatch.setenv("SP2_RTCORE_CACHE", str(tmp / "status-cache"))  # the status reads an empty cache
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    return repo


def _build(repo: Path, tmp: Path) -> None:
    """Build the daemon as a checkout does; its cache is tmp/built, which the status does not read."""
    env = {**os.environ, "SP2_RTCORE_CACHE": str(tmp / "built")}
    subprocess.run(["sh", str(repo / "deploy" / "build-rtcore.sh")], cwd=repo, env=env, check=True, capture_output=True)


def _hash(repo: Path) -> str:
    out = subprocess.run(
        ["sh", str(repo / "deploy" / "build-rtcore.sh"), "--hash"], cwd=repo, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def test_a_local_build_stamped_with_head_is_current(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    head = _hash(repo)
    b = rtenv.binary()
    assert (b.source, b.present, b.key, b.stale) == ("root", True, head, None)
    assert rtenv.runner("real") == ("rtcore", head)
    assert f"(key {head}, current)" in rtenv.runner_reason("real")


def test_a_local_build_stamped_for_another_key_is_stale_with_the_fix_and_is_not_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    built = _hash(repo)
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n# a later commit\n")
    _commit(repo, "later", "rtcore/Cargo.toml")
    head = _hash(repo)
    b = rtenv.binary()  # HEAD has moved under the build: a resolution asks git again, nothing is kept from before
    assert (b.source, b.key) == ("root", built)
    assert b.stale == f"stale (built for key {built}, HEAD is {head})"
    reason = rtenv.runner_reason("real")
    assert f"stale (built for key {built}, HEAD is {head})" in reason
    assert "fix: sh deploy/build-rtcore.sh" in reason
    assert rtenv.real_refusal() is None  # before B1 a stale daemon still runs; B1 turns stale into a refusal
    assert rtenv.runner("real") == ("rtcore", built)


def test_a_local_build_with_no_stamp_is_stale_and_its_key_is_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    local = repo / "rtcore" / "target" / "release" / "sp2-daemon"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"daemon")  # built by hand: nothing stamps it
    b = rtenv.binary()
    assert (b.source, b.path, b.key) == ("root", local, None)
    assert b.stale == "stale (key unknown: no stamp names this build)"
    assert "fix: sh deploy/build-rtcore.sh" in rtenv.runner_reason("real")


def test_a_stamp_names_its_bytes_so_a_binary_replaced_after_its_build_has_no_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    (repo / "rtcore" / "target" / "release" / "sp2-daemon").write_bytes(b"replaced after its build")
    b = rtenv.binary()
    assert (b.key, b.stale) == (None, "stale (key unknown: no stamp names this build)")


def test_binary_names_the_cache_it_came_from_and_the_key_it_was_built_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    key = _key()
    cached = cache / f"sp2-daemon-{key}"
    cached.write_text("#!/bin/sh\n")
    cached.chmod(0o755)
    _stamp(cached, key)
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.setenv("SP2_RTCORE_CACHE", str(cache))
    b = rtenv.binary()
    assert (b.source, b.path, b.key, b.stale) == ("cache", cached, key, None)
    expected = (
        f"no SP2_RTCORE: a real hub takes the daemon it finds; the daemon is the cached build {cached} (key {key})"
    )
    assert rtenv.runner_reason("real") == expected


def test_binary_names_the_env_daemon_and_the_key_its_stamp_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    key = _key()
    daemon = tmp_path / "sp2-daemon-abc123"  # the name says nothing about the key (rule 1)
    daemon.write_bytes(b"daemon")
    _stamp(daemon, key)
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(daemon))
    b = rtenv.binary()
    assert (b.source, b.path, b.key, b.stale) == ("env", daemon, key, None)
    expected = f"SP2_RTCORE=1: the Rust daemon; the daemon is SP2_DAEMON_BIN {daemon} (key {key})"
    assert rtenv.runner_reason("sim") == expected


def test_an_env_daemon_named_for_head_with_no_stamp_is_stale_by_rule_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    # named for HEAD's key, but nothing stamps it: the name is not evidence (rule 1)
    daemon = tmp_path / f"sp2-daemon-{_hash(repo)}"
    daemon.write_bytes(b"daemon")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(daemon))
    b = rtenv.binary()
    assert (b.source, b.key) == ("env", None)
    assert b.stale == "stale (key unknown: no stamp names this build)"
    assert "fix: sh deploy/build-rtcore.sh" in rtenv.runner_reason("real")


def test_an_env_daemon_stamped_for_another_key_is_stale_and_names_both_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    head = _hash(repo)
    daemon = tmp_path / "explicit" / "sp2-daemon"
    daemon.parent.mkdir()
    daemon.write_bytes(b"daemon")
    _stamp(daemon, "abc123")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(daemon))
    b = rtenv.binary()
    assert (b.key, b.stale) == ("abc123", f"stale (built for key abc123, HEAD is {head})")
    assert rtenv.real_refusal() is None  # a stale daemon still runs and is named (rule 13); B1 turns it into a refusal


def test_an_env_daemon_stamped_with_head_is_current_whatever_its_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    head = _hash(repo)
    daemon = tmp_path / "explicit" / "sp2-daemon"
    daemon.parent.mkdir()
    daemon.write_bytes(b"daemon")
    _stamp(daemon, head)
    monkeypatch.setenv("SP2_DAEMON_BIN", str(daemon))
    b = rtenv.binary()
    assert (b.key, b.stale) == (head, None)


def test_an_env_daemon_with_no_head_key_is_stale_and_names_why(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # no build-rtcore.sh here: HEAD's key cannot be read, so the stamp cannot be checked
    monkeypatch.setattr(paths, "ROOT", tmp_path)
    daemon = tmp_path / "sp2-daemon"
    daemon.write_bytes(b"daemon")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(daemon))
    b = rtenv.binary()
    assert (b.key, b.stale) == (None, "stale (key unknown: HEAD's key could not be read)")


def test_a_cached_daemon_with_no_stamp_is_stale_and_still_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    # the cache is keyed by HEAD, and its bytes are not stamped
    cached = tmp_path / "status-cache" / f"sp2-daemon-{_hash(repo)}"
    cached.parent.mkdir()
    cached.write_bytes(b"daemon")
    cached.chmod(0o755)
    b = rtenv.binary()
    assert (b.source, b.path, b.key) == ("cache", cached, None)
    assert b.stale == "stale (key unknown: no stamp names this build)"
    assert rtenv.runner("real") == ("rtcore", None)
    assert rtenv.real_refusal() is None


def test_a_local_build_the_cache_lacks_names_the_miss(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)  # built into tmp/built; the status cache (tmp/status-cache) holds no build for HEAD
    head = _hash(repo)
    b = rtenv.binary()
    assert (b.source, b.stale, b.cache_miss) == ("root", None, head)
    reason = rtenv.runner_reason("real")
    expected = f"(key {head}, current); no runnable cached build for key {head}; fix: sh deploy/build-rtcore.sh"
    assert expected in reason
    assert rtenv.real_refusal() is None  # the local build runs: a named fallback, not a refusal


def test_a_failed_lookup_is_asked_again_and_not_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    script = repo / "deploy" / "build-rtcore.sh"
    kept = tmp_path / "build-rtcore.sh.kept"
    script.rename(kept)
    assert rtenv.binary().lookup_why is not None  # no script: the lookup fails, and the record names why
    kept.rename(script)
    assert rtenv.binary().lookup_why is None  # the next resolution asks again: a failure is not remembered


def test_a_refusal_names_a_failed_lookup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    monkeypatch.setattr(paths, "ROOT", tmp_path)  # no deploy/build-rtcore.sh: the lookup fails and no daemon exists
    why = rtenv.real_refusal()
    assert why is not None
    assert "cached-daemon lookup failed (no " in why
    assert "Build it with deploy/build-rtcore.sh" in why


def test_a_real_start_asks_the_daemon_afresh_while_the_status_keeps_the_hubs_start_record(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#1456: a daemon built after the hub started is found by the start of a REAL session, which refused it with a fix already done (the start
    record said missing); one removed after the start is refused. The status of a hub, which asks nobody, keeps the record it took at start."""
    _fixture_repo(monkeypatch, tmp_path)
    daemon = tmp_path / "sp2-daemon-late"
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(daemon))
    monkeypatch.setattr(rtenv, "started", None)
    rtenv.start()  # the hub starts with no daemon
    daemon.write_bytes(b"")  # ...and a build comes after
    assert rtenv.real_refusal() is None
    assert rtenv.runner("real")[0] == "rtcore-missing"  # (the status: the hub's start record)
    rtenv.start()  # a hub that starts with the daemon...
    daemon.unlink()  # ...and loses it
    refusal = rtenv.real_refusal()
    assert refusal is not None and "REAL refuses the rtcore-missing runner" in refusal
    assert rtenv.runner("real")[0] == "rtcore"  # (the status: still the start record)


def test_a_refusal_with_no_local_build_names_the_cache_miss(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    head = _hash(repo)
    cache = tmp_path / "status-cache"
    cache.mkdir()
    (cache / f"sp2-daemon-{head}").write_text("")  # present but not executable: no runnable build for HEAD
    why = rtenv.real_refusal()
    assert why is not None
    assert f"no runnable cached build for key {head}" in why


def test_the_status_reports_the_daemon_a_machine_launched_with(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    built = _hash(repo)
    launched = RtMachine("/dev/null", IDENTITY, rtenv.binary())  # what machsel does at launch
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n# a later commit\n")
    _commit(repo, "later", "rtcore/Cargo.toml")
    head = _hash(repo)
    assert rtenv.binary().stale == f"stale (built for key {built}, HEAD is {head})"  # a fresh resolution sees the move
    out = realreport.runner_of(launched, emulated=False)
    assert (out["daemon"], out["daemon_stale"]) == (built, None)  # the record it launched with, not HEAD now
    assert f"(key {built}, current)" in out["runner_why"]


# --- #1383 round 5, rule 2: the cache write and --ship both stamp the binary they write ---


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _key_of(repo: Path, binary: Path) -> str:
    out = subprocess.run(
        ["sh", str(repo / "deploy" / "build-rtcore.sh"), "--key-of", str(binary)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def test_a_cache_write_stamps_the_cached_binary_beside_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    key = _hash(repo)
    cached = tmp_path / "built" / f"sp2-daemon-{key}"
    assert (tmp_path / "built" / f"sp2-daemon-{key}.stamp").read_text() == f"{key} {_sha256(cached)}\n"
    assert _key_of(repo, cached) == key  # `--key-of` reads the cache's stamp as it reads the local build's


def test_an_env_daemon_that_is_a_cache_write_is_current_by_its_stamp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    key = _hash(repo)
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "built" / f"sp2-daemon-{key}"))
    b = rtenv.binary()
    assert (b.source, b.key, b.stale) == ("env", key, None)


def test_a_cached_binary_with_no_stamp_is_built_again_and_stamped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A cache entry written before the stamp existed has no proof of its bytes: the next build writes it again, with its stamp."""
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    key = _hash(repo)
    cached = tmp_path / "built" / f"sp2-daemon-{key}"
    cached.with_name(cached.name + ".stamp").unlink()
    cached.write_bytes(b"a binary nobody can vouch for")
    _build(repo, tmp_path)
    assert cached.read_bytes() == b"daemon" and _key_of(repo, cached) == key


def _ship_rig(monkeypatch: pytest.MonkeyPatch, tmp: Path) -> tuple[Path, dict[str, str]]:
    """A fixture checkout whose felix is this machine's own HOME: a fake ssh runs the remote command here, so what --ship sends lands in tmp/home."""
    repo = _fixture_repo(monkeypatch, tmp)
    (repo / "tools").mkdir()
    (repo / "tools" / "plat.sh").write_text(
        "ops_need() { :; }\nops_get() { echo felix-host; }\nplat_machine() { echo oscar; }\n"
    )
    ssh = tmp / "fake-bin" / "ssh"
    ssh.write_text(
        '#!/bin/sh\n# ssh -o BatchMode=yes HOST COMMAND: the command runs here, with this HOME\nshift 3\nexec sh -c "$1"\n'
    )
    ssh.chmod(0o755)
    (tmp / "home").mkdir(exist_ok=True)
    return repo, {**os.environ, "SP2_RTCORE_CACHE": str(tmp / "built")}


def needs_arm_mac(fn):
    """--ship refuses anything but Darwin/arm64: on any other host these tests skip, declared (tests/allowance.py)."""
    fn = allowed(premise="--ship refuses anything but Darwin/arm64: this host is not a Mac")(fn)
    return pytest.mark.needs_host("macos", "--ship refuses anything but Darwin/arm64")(fn)


@needs_arm_mac
def test_ship_stamps_the_binary_it_sends_so_felix_s_env_source_judges_it_current(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo, env = _ship_rig(monkeypatch, tmp_path)
    shipped_ok = subprocess.run(
        ["sh", str(repo / "deploy" / "build-rtcore.sh"), "--ship"], cwd=repo, env=env, capture_output=True
    )
    assert shipped_ok.returncode == 0
    key = _hash(repo)
    shipped = tmp_path / "home" / ".cache" / "sp2-rtcore" / f"sp2-daemon-{key}"
    assert (shipped.with_name(shipped.name + ".stamp")).read_text() == f"{key} {_sha256(shipped)}\n"
    monkeypatch.setenv("SP2_DAEMON_BIN", str(shipped))
    b = rtenv.binary()
    assert (b.source, b.key, b.stale) == ("env", key, None)


@needs_arm_mac
def test_ship_sends_a_binary_whose_cache_stamp_was_wrong_only_after_writing_it_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo, env = _ship_rig(monkeypatch, tmp_path)
    script = str(repo / "deploy" / "build-rtcore.sh")
    subprocess.run(["sh", script], cwd=repo, env=env, check=True, capture_output=True)
    key = _hash(repo)
    (tmp_path / "built" / f"sp2-daemon-{key}.stamp").write_text(f"{key} {'0' * 64}\n")  # a stamp for other bytes
    assert subprocess.run(["sh", script, "--ship"], cwd=repo, env=env, capture_output=True).returncode == 0
    shipped = tmp_path / "home" / ".cache" / "sp2-rtcore" / f"sp2-daemon-{key}"
    assert _key_of(repo, shipped) == key  # what arrived is vouched for by what arrived with it


# --- #1383 round 5, rule 3: a hub resolves its daemon once, at start; a status report spawns nothing ---


def _count_subprocesses(monkeypatch: pytest.MonkeyPatch) -> list:
    """Every subprocess rtenv starts from here on (build-rtcore.sh, git), counted and still run."""
    calls: list = []
    real = subprocess.run
    monkeypatch.setattr(rtenv.subprocess, "run", lambda *a, **k: calls.append(a) or real(*a, **k))
    return calls


def test_an_absent_hubs_status_reads_the_record_resolved_at_start_and_spawns_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    head = _hash(repo)
    monkeypatch.setattr(rtenv, "started", None)  # (restored after the test: start() sets a module record)
    started = rtenv.start()  # the hub's one resolution (host/server.py main)
    assert (started.key, started.stale) == (head, None)
    calls = _count_subprocesses(monkeypatch)
    out = realreport.runner_of(AbsentMachine("no device"), emulated=False)
    assert calls == []  # a status report asks nobody
    assert f"(key {head}, current)" in out["runner_why"]
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n# a later commit\n")
    _commit(repo, "later", "rtcore/Cargo.toml")
    calls.clear()  # (the test's own git ran through the same module: only what the status asks counts)
    out = realreport.runner_of(AbsentMachine("no device"), emulated=False)
    assert calls == [] and f"(key {head}, current)" in out["runner_why"]  # the record, not HEAD now


def test_the_facts_and_the_runner_a_hub_serves_spawn_nothing_after_its_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    head = _hash(repo)
    monkeypatch.setattr(rtenv, "started", None)
    rtenv.start()
    calls = _count_subprocesses(monkeypatch)
    assert rtenv.runner("real") == ("rtcore", head)
    assert rtenv.runner_reason("real").startswith("no SP2_RTCORE: a real hub takes the daemon it finds")
    assert calls == []


# --- rule 4: the launch record carries the sha, the key it was launched for and the sha256 ---


def test_the_launch_record_carries_the_sha_the_key_and_the_bytes_digest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    b = rtenv.binary()
    assert (b.sha, b.launch_key, b.sha256) == (_head_sha(repo), _hash(repo), _sha256(b.path))


def test_a_missing_daemon_has_no_digest_and_a_checkout_outside_git_has_no_sha(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "nowhere"))
    monkeypatch.setattr(paths, "ROOT", tmp_path)  # no git, no script
    b = rtenv.binary()
    assert (b.sha, b.launch_key, b.sha256, b.present) == (None, None, None, False)


def test_the_status_reports_the_sha_and_key_a_machine_launched_for_after_head_moves(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    launched = RtMachine("/dev/null", IDENTITY, rtenv.binary())
    sha, key, digest = _head_sha(repo), _hash(repo), launched.binary.sha256
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n# a later commit\n")
    _commit(repo, "later", "rtcore/Cargo.toml")
    out = realreport.runner_of(launched, emulated=False)
    assert (out["daemon_sha"], out["daemon_launch_key"], out["daemon_sha256"]) == (sha, key, digest)
    assert _head_sha(repo) != sha  # (HEAD moved; the status did not follow)


def test_the_e2e_daemon_is_rebuilt_when_the_stamp_names_another_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#1455: a binary left from an earlier build is not the daemon of this commit. The #1383 stamp says so, and the helper builds again."""
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n# a later commit\n")
    _commit(repo, "later", "rtcore/Cargo.toml")
    head = _hash(repo)
    before = rtenv.binary()
    assert before.stale is not None and before.key != head, "the fixture must leave a stale stamped build"
    found = sp2_daemon_binary()
    after = rtenv.binary()
    assert (after.path, after.key, after.stale) == (found, head, None)


def test_the_e2e_daemon_is_not_rebuilt_when_the_stamp_names_head(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    cargo = tmp_path / "fake-bin" / "cargo"
    cargo.write_text("#!/bin/sh\necho cargo ran >&2; exit 1\n")  # a build now would fail the test
    assert sp2_daemon_binary() == rtenv.binary().path


def test_a_session_launch_in_a_test_run_builds_a_missing_daemon(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#1332: a session's launch resolves the daemon through machsel's `rtenv`, and resolution alone never builds, so on a node whose cache
    lacks HEAD's key every session-path test failed `binary not found`. In a test run machsel's `rtenv` is tests/rtstub.py BuildingEnv
    (tests/conftest.py): a missing daemon is built there and the launch gets the current one."""
    from host.session import machsel

    repo = _fixture_repo(monkeypatch, tmp_path)
    before = rtenv.binary()
    assert not before.present, "the fixture must start with no daemon built"
    found = machsel.rtenv.binary()
    after = rtenv.binary()
    assert (found.path, found.present, found.stale) == (after.path, True, None) and found.key == _hash(repo)


def test_a_session_launch_in_a_test_run_takes_a_current_daemon_as_resolved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A current daemon is returned as resolved, not built again, and so is one SP2_DAEMON_BIN names (the caller's choice: a test that stands
    in RtMachine names a placeholder); every other name of machsel's `rtenv` is the module's own."""
    from host.session import machsel

    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    cargo = tmp_path / "fake-bin" / "cargo"
    cargo.write_text("#!/bin/sh\necho cargo ran >&2; exit 1\n")  # a build now would fail the test
    assert machsel.rtenv.binary() == rtenv.binary()
    assert machsel.rtenv.enabled is rtenv.enabled and machsel.rtenv.real_refusal is rtenv.real_refusal
    named = tmp_path / "placeholder-daemon"
    named.write_bytes(b"not a daemon")  # no stamp: stale
    monkeypatch.setenv("SP2_DAEMON_BIN", str(named))
    found = machsel.rtenv.binary()
    assert (found.source, found.path) == ("env", named) and found.stale is not None


def test_the_e2e_daemon_of_a_dirty_rtcore_tree_is_refused_not_guessed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The script keys a build by the committed tree and refuses to cache a dirty one: the helper reports that, it does not run the old daemon."""
    repo = _fixture_repo(monkeypatch, tmp_path)
    _build(repo, tmp_path)
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n# a later commit\n")
    _commit(repo, "later", "rtcore/Cargo.toml")
    (repo / "rtcore" / "Cargo.toml").write_text("[workspace]\n# not committed\n")
    with pytest.raises(pytest.fail.Exception, match="dirty rtcore"):
        sp2_daemon_binary()


def test_the_e2e_daemon_named_by_env_must_be_current_too(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    named = tmp_path / "named-daemon"
    named.write_bytes(b"daemon")  # built by hand: no stamp names it
    monkeypatch.setenv("SP2_DAEMON_BIN", str(named))
    with pytest.raises(pytest.fail.Exception, match="stale \\(key unknown: no stamp names this build\\)"):
        sp2_daemon_binary()
    assert repo.is_dir()


@pytest.mark.parametrize("name", ["rust-toolchain.toml", "firmware/g474/core/fw_cfg.h"])
def test_a_change_to_any_one_input_file_outside_rtcore_changes_the_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    """sp2-core reads fw_cfg.h at build time (rtcore/crates/sp2-core/build.rs): a header-only change must name another daemon, or tests and deploy
    run the cached one with the board's old numbers (max-physical-lab/stewart-platform-2-0#1455, the same class)."""
    repo = _fixture_repo(monkeypatch, tmp_path)
    before = _hash(repo)
    (repo / name).write_text((repo / name).read_text() + "\n# changed\n")
    _commit(repo, f"{name} changed", name)
    assert _hash(repo) != before, f"the key ignores {name}"


def test_an_uncommitted_change_to_an_input_file_is_refused_like_one_in_rtcore(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _fixture_repo(monkeypatch, tmp_path)
    header = repo / "firmware" / "g474" / "core" / "fw_cfg.h"
    header.write_text(header.read_text() + "#define FW_PLAY_DT 0.5e-3\n")
    env = {**os.environ, "SP2_RTCORE_CACHE": str(tmp_path / "built")}
    ran = subprocess.run(
        ["sh", str(repo / "deploy" / "build-rtcore.sh")], cwd=repo, env=env, capture_output=True, text=True
    )
    assert ran.returncode == 2 and "refusing to cache dirty rtcore/" in ran.stderr, (ran.returncode, ran.stderr)


def test_every_input_file_is_in_lints_rust_stage_and_in_the_workflow_paths_and_the_build_script_reads_only_listed_files() -> (
    None
):
    """The one list (deploy/rtcore-inputs.txt) is what lint's rs_changed reads; the workflow's paths filter is static YAML, so it is held to the list
    here; and a file build.rs names to cargo (`rerun-if-changed`) that is not in the list is a build input the key forgets."""
    inputs = _inputs()
    assert "firmware/g474/core/fw_cfg.h" in inputs
    assert "deploy/rtcore-inputs.txt" in (ROOT / "tools" / "lint.sh").read_text()
    workflow = (ROOT / ".github" / "workflows" / "rtcore.yml").read_text()
    for name in inputs:
        assert workflow.count(f'"{name}"') == 2, f"{name} is not in both paths filters of rtcore.yml"
    build_rs = (ROOT / "rtcore" / "crates" / "sp2-core" / "build.rs").read_text()
    assert "firmware/g474/core/fw_cfg.h" in build_rs and "../../../" in build_rs
    for header in re.findall(r'"\.\./\.\./\.\./([^"]+)"', build_rs):
        assert header in inputs, f"build.rs reads {header}, which deploy/rtcore-inputs.txt does not list"
