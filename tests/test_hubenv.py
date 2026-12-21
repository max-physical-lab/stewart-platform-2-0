"""deploy/hubenv.sh: sets one key of a hub's env file (backup first, other keys kept, a missing key appended) and restarts only
that hub; bad arguments and a missing file change nothing and restart nothing. launchctl is a PATH shim: nothing is restarted."""

import subprocess
from pathlib import Path

import pytest

from tests.deploy_harness import shims

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "hubenv.sh"


def run(tmp: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**shims(tmp, launchctl=""), "SP2_STATE_DIR": str(tmp / "state")}
    return subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)


def env_file(tmp: Path, svc: str, text: str) -> Path:
    f = tmp / "state" / "env" / f"{svc}.env"
    f.parent.mkdir(parents=True)
    f.write_text(text)
    return f


def calls(tmp: Path) -> list[str]:
    c = tmp / "calls"
    return c.read_text().splitlines() if c.exists() else []


def test_replaces_the_key_keeps_the_rest_and_restarts_that_hub(tmp_path):
    f = env_file(tmp_path, "real", "SP2_MACHINE=real:/dev/x\nSP2_BALL=pingpong\nSP2_STAGE_MAX=0.2\n")
    r = run(tmp_path, "real", "SP2_BALL=tennis")
    assert r.returncode == 0, r.stderr
    assert sorted(f.read_text().splitlines()) == ["SP2_BALL=tennis", "SP2_MACHINE=real:/dev/x", "SP2_STAGE_MAX=0.2"]
    assert "SP2_BALL=pingpong -> SP2_BALL=tennis" in r.stdout
    (bak,) = f.parent.glob("real.env.bak-*")
    assert bak.read_text() == "SP2_MACHINE=real:/dev/x\nSP2_BALL=pingpong\nSP2_STAGE_MAX=0.2\n"
    (call,) = calls(tmp_path)
    assert call.startswith("launchctl kickstart -k gui/") and call.endswith("/com.stewart2.real")


def test_appends_a_missing_key(tmp_path):
    f = env_file(tmp_path, "sim", "SP2_MACHINE=emu\n")
    r = run(tmp_path, "sim", "SP2_BALL=tennis")
    assert r.returncode == 0, r.stderr
    assert f.read_text() == "SP2_MACHINE=emu\nSP2_BALL=tennis\n" and "(SP2_BALL unset)" in r.stdout
    assert calls(tmp_path)[0].endswith("/com.stewart2.sim")


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("camd", "SP2_BALL=tennis"), "usage"),
        (("real", "SP2_BALL"), "is not KEY=VALUE"),
        (("real", "sp2_ball=tennis"), "is not an environment name"),
        (("real", "SP2_BALL.X=1"), "is not an environment name"),
    ],
)
def test_refuses_bad_arguments_and_touches_nothing(tmp_path, args, says):
    f = env_file(tmp_path, "real", "SP2_BALL=pingpong\n")
    r = run(tmp_path, *args)
    assert r.returncode == 64 and says in r.stderr
    assert f.read_text() == "SP2_BALL=pingpong\n" and not list(f.parent.glob("*.bak-*")) and calls(tmp_path) == []


def test_refuses_a_hub_that_was_never_deployed(tmp_path):
    r = run(tmp_path, "real", "SP2_BALL=tennis")
    assert r.returncode == 1 and "deploy-felix.sh real" in r.stderr and calls(tmp_path) == []
