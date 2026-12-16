"""The camd launcher (#548): a live deploy leaves ~/sp2-state/camd.command as deploy/camd.command says and says the camd loop must restart when
it changed; the loop reads the launcher again at each restart. Fakes only: PATH shims, HOME is the test's, nothing runs on felix."""

import os
import shutil
import subprocess
from pathlib import Path

from tests.deploy_harness import DEPLOY, ops_sh, shims

HOOK = DEPLOY / "hooks" / "launcher.sh"
LAUNCHER = DEPLOY / "camd.command"


def staged(tmp: Path) -> Path:
    """A staged checkout: the hook and the launcher it ships, as hwc's deploy.sh runs the hook in it."""
    s = tmp / "staged"
    (s / "deploy" / "hooks").mkdir(parents=True)
    shutil.copy(HOOK, s / "deploy" / "hooks" / "launcher.sh")
    shutil.copy(LAUNCHER, s / "deploy" / "camd.command")
    return s


def run_hook(tmp: Path, s: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(s / "deploy" / "hooks" / "launcher.sh")],
        env={**os.environ, "HOME": str(tmp / "home")},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_a_deploy_writes_the_launcher_it_ships_when_none_is_there(tmp_path):
    r = run_hook(tmp_path, staged(tmp_path))
    dst = tmp_path / "home" / "sp2-state" / "camd.command"
    assert r.returncode == 0, r.stderr
    assert dst.read_text() == LAUNCHER.read_text() and os.access(dst, os.X_OK)
    assert "was missing; rewritten" in r.stdout and "camd's Terminal loop must restart" in r.stdout


def test_a_stale_launcher_is_replaced_and_the_loop_must_restart(tmp_path):
    dst = tmp_path / "home" / "sp2-state" / "camd.command"
    dst.parent.mkdir(parents=True)
    dst.write_text("#!/bin/zsh -l\n# the 12-06 launcher\n")
    r = run_hook(tmp_path, staged(tmp_path))
    assert r.returncode == 0, r.stderr
    assert dst.read_text() == LAUNCHER.read_text()
    assert "was different; rewritten" in r.stdout and "camd's Terminal loop must restart" in r.stdout


def test_an_up_to_date_launcher_is_left_alone(tmp_path):
    dst = tmp_path / "home" / "sp2-state" / "camd.command"
    dst.parent.mkdir(parents=True)
    shutil.copy(LAUNCHER, dst)
    inode = dst.stat().st_ino
    r = run_hook(tmp_path, staged(tmp_path))
    assert r.returncode == 0 and r.stdout == "" and dst.stat().st_ino == inode  # no rewrite, nothing to say


def test_the_loop_reads_the_launcher_again_at_its_next_restart(tmp_path):
    """The loop's passes are fresh processes on the file: a launcher rewritten while the loop runs is what its next restart runs. The first
    sleep rewrites the file (as a deploy would), the second ends the loop; camd exits at once (sp2-host.sh exits 2)."""
    home = tmp_path / "home"
    (home / "deploy" / "real" / "deploy").mkdir(parents=True)
    (home / "deploy" / "real" / "deploy" / "sp2-host.sh").write_text("exit 2\n")
    (home / "sp2-state" / "logs").mkdir(parents=True)
    launcher = tmp_path / "camd.command"
    launcher.write_text(LAUNCHER.read_text())
    v2 = tmp_path / "camd.v2"
    v2.write_text(LAUNCHER.read_text().replace("camd start (", "camd START ("))
    sleep = (
        f'n=$(cat "{tmp_path}/n" 2>/dev/null || echo 0); echo $((n + 1)) > "{tmp_path}/n"; '
        f'if [ "$n" = 0 ]; then cp "{v2}" "{launcher}"; else kill -TERM "$PPID"; fi'
    )
    env = {**shims(tmp_path, lsof="exit 1", sleep=sleep), "HOME": str(home)}
    subprocess.run(["zsh", str(launcher)], env=env, capture_output=True, text=True, timeout=60)
    out = (home / "sp2-state" / "logs" / "camd.out.log").read_text()
    assert out.count("camd start (") == 1 and out.count("camd START (") == 1, out


def release(tmp: Path, name: str) -> Path:
    """A checkout as a deploy leaves it: the service wrapper, the table, and a `.hwc-ops` whose service-host.sh says where it was sent."""
    r = tmp / "home" / "deploy" / name
    (r / "deploy").mkdir(parents=True)
    (r / "tools").mkdir()
    shutil.copy(DEPLOY / "sp2-host.sh", r / "deploy" / "sp2-host.sh")
    shutil.copy(DEPLOY / "ops.json", r / "deploy" / "ops.json")
    shutil.copy(DEPLOY.parent / "tools" / "plat.sh", r / "tools" / "plat.sh")
    shutil.copytree(ops_sh(), r / ".hwc-ops")
    (r / ".hwc-ops" / "service-host.sh").write_text(
        '. "$HWC_OPS_SH/ops-lib.sh"\necho "tools=$HWC_OPS_SH root=$(ops_root)"\nenv | grep -E "^(HWC_|SP2_|UV_|VIRTUAL_ENV|JOBDESK_)"\n'
    )
    return r


def test_camd_runs_the_deploy_whatever_checkout_its_window_inherited(tmp_path):
    """#1190: the Terminal window was opened from a jobdesk task of the main checkout, so HWC_OPS_FILE / HWC_OPS_SH / UV_* named that one, and
    every restart ran its code instead of ~/deploy/real's."""
    real, other = release(tmp_path, "sp2-abc123456789"), release(tmp_path, "sp2-000000000000")
    home = tmp_path / "home"
    (home / "deploy" / "real").symlink_to("sp2-abc123456789")
    (home / "sp2-state" / "logs").mkdir(parents=True)
    env = {
        **shims(tmp_path, lsof="exit 1"),
        "HOME": str(home),
        "HWC_OPS_FILE": str(other / "deploy" / "ops.json"),
        "HWC_OPS_SH": str(other / ".hwc-ops"),
        "HWC_ROOT": str(other),
        "HWC_STATE_DIR": str(other / "state"),
        "SP2_STATE_DIR": str(other / "state"),
        "UV_PROJECT_ENVIRONMENT": str(other / ".venv"),
        "JOBDESK_TASK": "21a3ab56b188",
    }
    subprocess.run(["zsh", str(LAUNCHER), "--once"], env=env, capture_output=True, text=True, timeout=30)
    out = (home / "sp2-state" / "logs" / "camd.out.log").read_text()
    assert f"tools={real.resolve()}/.hwc-ops root={real.resolve()}\n" in out, out
    assert str(other) not in out and "JOBDESK_TASK" not in out, out


def test_a_service_wrapper_runs_its_own_checkout_by_itself(tmp_path):
    """The same from any caller (a hand run, `open`, launchd): the wrapper alone decides, not the launcher above."""
    real, other = release(tmp_path, "sp2-abc123456789"), release(tmp_path, "sp2-000000000000")
    env = {
        **os.environ,
        "HWC_OPS_FILE": str(other / "deploy" / "ops.json"),
        "HWC_OPS_SH": str(other / ".hwc-ops"),
        "HWC_ROOT": str(other),
    }
    r = subprocess.run(
        ["sh", str(real / "deploy" / "sp2-host.sh"), "camd"], env=env, capture_output=True, text=True, timeout=30
    )
    assert f"tools={real.resolve()}/.hwc-ops root={real.resolve()}\n" in r.stdout, r.stdout + r.stderr
