"""#1285: a deploy never runs the frozen Python runner without a trace. env.sh marks a service that wants the Rust daemon but has none cached for
its commit's key (SP2_RTCORE_MISSING=<key>; an explicit SP2_RTCORE=0 is the only legacy route); the deploy's check refuses the marker
(host/tools/preflight.py daemon_problems); each hub reports the runner it uses (/api/deploy runner, /api/hubs runner)."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from core import paths
from host.rtclient import env as rtenv
from host.rtclient.machine import RtMachine
from host.served import realreport
from host.tools import hubs, preflight

ROOT = Path(__file__).resolve().parent.parent
ENV_SH = ROOT / "deploy" / "hooks" / "env.sh"
PROBE = '. "$ENV_SH"; printf "%s|%s\\n" "${SP2_RTCORE_MISSING-}" "${SP2_DAEMON_BIN-}"'


def _key() -> str:
    out = subprocess.run(
        ["sh", str(ROOT / "deploy" / "build-rtcore.sh"), "--hash"], capture_output=True, text=True, check=True, cwd=ROOT
    )
    return out.stdout.strip()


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
    binary.write_text("")
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(binary))
    assert rtenv.runner("sim") == ("rtcore", "abc123")


def test_runner_says_missing_when_the_named_daemon_is_not_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "sp2-daemon-zzz"))
    assert rtenv.runner("sim") == ("rtcore-missing", "zzz")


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
    binary = tmp_path / "sp2-daemon-abc123"
    binary.write_text("")
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(binary))
    out = realreport.runner_of(RtMachine.__new__(RtMachine), emulated=True)
    assert out == {"runner": "rtcore", "daemon": "abc123", "runner_why": "SP2_RTCORE=1: the Rust daemon"}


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


def test_daemon_bin_falls_back_to_the_local_build_when_nothing_is_cached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / f"sp2-daemon-{_key()}").write_text("")  # present but not executable: not a cached daemon
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.setenv("SP2_RTCORE_CACHE", str(cache))
    local = {ROOT / "rtcore" / "target" / "release", ROOT / "rtcore" / "target" / "debug"}
    assert rtenv.daemon_bin().parent in local
    assert "lookup failed" not in rtenv.runner_reason("real")  # a lookup that succeeds is not reported as a failure


def test_daemon_bin_falls_through_when_the_lookup_has_no_script(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    monkeypatch.setattr(paths, "ROOT", tmp_path)  # a checkout without deploy/build-rtcore.sh
    assert rtenv.daemon_bin() == tmp_path / "rtcore" / "target" / "debug" / "sp2-daemon"
    assert "cached-daemon lookup failed (no " in rtenv.runner_reason("real")


def test_a_lookup_that_runs_and_fails_names_its_cause(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "deploy").mkdir()
    shutil.copy(ROOT / "deploy" / "build-rtcore.sh", tmp_path / "deploy" / "build-rtcore.sh")
    monkeypatch.delenv("SP2_DAEMON_BIN", raising=False)
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "no-repository"))  # git finds no repository, wherever tmp_path is
    monkeypatch.setattr(paths, "ROOT", tmp_path)
    assert "cached-daemon lookup failed (build-rtcore: cannot resolve HEAD:rtcore)" in rtenv.runner_reason("real")
