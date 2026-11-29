"""deploy/: the plists render and lint; sp2-host.sh waits for its address and execs with the service's environment; install.sh
refuses real when the gate does; deploy-felix.sh never kickstarts a non-sim service without the gate just before. Shell tools run
against PATH shims (ifconfig, uv, launchctl): nothing is loaded into launchd, nothing is started."""

import os
import plistlib
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
SERVICES = ("sim", "real", "camd", "backup")


def render(svc: str, home: str = "/Users/someone") -> str:
    return (DEPLOY / "launchd" / f"com.stewart2.{svc}.plist.in").read_text().replace("@HOME@", home).replace("@SVC@", svc)


def test_plist_templates_render_and_lint(tmp_path):
    for svc in SERVICES:
        text = render(svc)
        assert "@HOME@" not in text and "@SVC@" not in text, svc
        p = plistlib.loads(text.encode())
        assert p["Label"] == f"com.stewart2.{svc}"
        if svc == "backup":
            assert p["ProgramArguments"][:4] == ["/Users/someone/.local/bin/uv", "run", "--no-project", "/bin/bash"] and not p["RunAtLoad"]
            assert p["StartCalendarInterval"] == {"Hour": 4, "Minute": 20}
        else:
            assert p["ProgramArguments"] == ["/bin/sh", f"/Users/someone/deploy/{svc}/deploy/sp2-host.sh", svc]
            assert p["KeepAlive"] == {"SuccessfulExit": False} and p["ExitTimeOut"] == 60 and p["RunAtLoad"]
            assert p["ThrottleInterval"] == (30 if svc == "real" else 10)
            assert p["StandardErrorPath"] == f"/Users/someone/sp2-state/logs/{svc}.err.log"
        if sys.platform == "darwin":
            f = tmp_path / f"{svc}.plist"
            f.write_text(text)
            assert subprocess.run(["plutil", "-lint", str(f)], capture_output=True).returncode == 0, svc
    if sys.platform != "darwin":
        pytest.skip("plutil -lint is macOS's; the plists were parsed with plistlib only")


def shims(tmp: Path, **scripts: str) -> dict:
    """PATH with these commands first (each a sh script body); every call is appended to tmp/calls."""
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    for name, body in scripts.items():
        f = b / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> {tmp}/calls\n{body}\n')
        f.chmod(0o755)
    return {**os.environ, "PATH": f"{b}:{os.environ['PATH']}"}


def host_env(tmp: Path, svc: str, lines: str, **scripts: str) -> dict:
    state = tmp / "state"
    (state / "env").mkdir(parents=True)
    (state / "env" / f"{svc}.env").write_text(lines)
    return {**shims(tmp, **scripts), "SP2_STATE_DIR": str(state), "SP2_WAIT_S": "1"}


UV_RECORD = 'env | grep "^SP2_" > "$(dirname "$0")/../uv-env"; for a in "$@"; do echo "$a"; done > "$(dirname "$0")/../uv-argv"'


def test_sp2_host_waits_for_address(tmp_path):
    env = host_env(tmp_path, "sim", "SP2_MACHINE=sim\n", ifconfig="echo 'inet 10.0.0.2 netmask 0xff'", uv=UV_RECORD)
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "sim"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 75 and "100.118.39.104 is not up" in r.stderr
    assert not (tmp_path / "uv-argv").exists()


def test_sp2_host_execs_with_env(tmp_path):
    up = "echo 'inet 100.118.39.104 netmask 0xffffffff'"
    env = host_env(tmp_path, "real", "SP2_MACHINE=real:/dev/x\nSP2_RIG=crank-level\n", ifconfig=up, uv=UV_RECORD)
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "real"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    argv = (tmp_path / "uv-argv").read_text().split()
    assert argv[:7] == ["run", "--frozen", "python", "-m", "host.server", "8731", "100.118.39.104"]
    assert argv[7:11] == ["--machine", "real:/dev/x", "--rig", "crank-level"] and argv[11] == "--log"
    assert argv[12].startswith(str(tmp_path / "state" / "links" / "link-")) and argv[12].endswith(".jsonl")
    envs = (tmp_path / "uv-env").read_text()
    assert "SP2_SERVICE=real" in envs and "SP2_ALLOW=100.79.106.79" in envs and f"SP2_STATE_DIR={tmp_path / 'state'}" in envs


def test_sp2_host_sim_has_no_log_and_rotates(tmp_path):
    env = host_env(tmp_path, "sim", "SP2_MACHINE=sim\n", ifconfig="echo 'inet 100.118.39.104 netmask 0xffffffff'", uv=UV_RECORD)
    logs = tmp_path / "state" / "logs"
    logs.mkdir()
    (logs / "sim.err.log").write_bytes(b"x" * 2048)
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "sim"], env={**env, "SP2_LOG_MAX_MB": "0"}, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "uv-argv").read_text().split()[5:] == ["8730", "100.118.39.104", "--machine", "sim"]
    assert (logs / "sim.err.log").stat().st_size == 0 and (logs / "sim.err.log.1").stat().st_size == 2048


def test_install_refuses_real_when_gate_fails(tmp_path):
    env = {**shims(tmp_path, uv="exit 2", launchctl="exit 0", plutil="exit 0"), "HOME": str(tmp_path), "SP2_STATE_DIR": str(tmp_path / "s")}
    r = subprocess.run(["sh", str(DEPLOY / "install.sh"), "real"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "refuses real" in r.stderr
    calls = (tmp_path / "calls").read_text()
    assert "launchctl" not in calls and not (tmp_path / "Library").exists()


def test_install_renders_bootstraps_and_is_idempotent(tmp_path):
    loaded = tmp_path / "loaded"
    lc = f'case "$1" in print) [ -e {loaded} ] ;; bootstrap) : > {loaded} ;; esac'
    env = {**shims(tmp_path, launchctl=lc), "HOME": str(tmp_path), "SP2_STATE_DIR": str(tmp_path / "s")}
    if sys.platform != "darwin":
        env = {**shims(tmp_path, launchctl=lc, plutil="exit 0"), "HOME": str(tmp_path), "SP2_STATE_DIR": str(tmp_path / "s")}
    run = lambda *a: subprocess.run(["sh", str(DEPLOY / "install.sh"), *a], env=env, capture_output=True, text=True, timeout=30)  # noqa: E731
    r = run("sim")
    assert r.returncode == 0, r.stderr
    dest = tmp_path / "Library/LaunchAgents/com.stewart2.sim.plist"
    assert dest.read_text() == render("sim", str(tmp_path)) and (tmp_path / "s/logs").is_dir()
    assert "nothing to do" in run("sim").stdout
    assert run("sim", "--uninstall").returncode == 0 and not dest.exists() and list((tmp_path / "s/legacy").iterdir())


def test_deploy_script_never_kickstarts_real_without_gate():
    lines = (DEPLOY / "deploy-felix.sh").read_text().splitlines()
    kicks = [i for i, ln in enumerate(lines) if "launchctl kickstart" in ln and not ln.lstrip().startswith("#")]
    gates = [i for i, ln in enumerate(lines) if ln.strip() == '[ "$svc" = sim ] || gate "$staging"']
    links = [i for i, ln in enumerate(lines) if ln.strip().startswith("ln -sfn") and "$sha12" in ln]
    assert kicks and gates and links
    last_gate = max(gates)
    assert links[0] == last_gate + 1  # the gate, then at once the switch: no step between them
    assert all(k > last_gate for k in kicks)


def test_shell_tools_parse():
    for f in ("sp2-host.sh", "install.sh", "deploy-felix.sh"):
        assert subprocess.run(["sh", "-n", str(DEPLOY / f)]).returncode == 0, f
    if shutil.which("bash"):
        assert subprocess.run(["bash", "-n", str(DEPLOY / "backup.sh")]).returncode == 0


def harvest(tmp: Path, stale: str):
    lane, dep = tmp / "lane", tmp / "deploy" / "sp2-abcdef123456"
    (lane / "web/assets").mkdir(parents=True)
    (lane / "web/assets/rig.json").write_text("{}")
    (lane / "cad/out").mkdir(parents=True)
    (dep / "web").mkdir(parents=True)
    (dep / "cad").mkdir()
    env = {**shims(tmp, uv=f"printf '%s' '{stale}'"), "SP2_STATE_DIR": str(tmp / "s"), "SP2_DEPLOY_DIR": str(tmp / "deploy")}
    return subprocess.run(["sh", str(DEPLOY / "harvest-assets.sh"), str(lane), "abcdef123456"], env=env, capture_output=True,
                          text=True, timeout=30), dep


def test_harvest_refuses_stale(tmp_path):
    r, dep = harvest(tmp_path, "motion_space.json  stale: rig.json")
    assert r.returncode == 4 and "stale" in r.stderr and not (tmp_path / "s/deploy.log").exists()


def test_harvest_clones_and_logs(tmp_path):
    r, dep = harvest(tmp_path, "")
    assert r.returncode == 0, r.stderr
    assert (dep / "web/assets/rig.json").exists() and (dep / "cad/out").is_dir()
    assert '"assets":"harvested"' in (tmp_path / "s/deploy.log").read_text()


def felix_deploy(tmp: Path, *, installed: bool = True, live: bool = True, link: str | None = None, fresh_rc: int = 0,
                 answers: bool = False) -> tuple[subprocess.CompletedProcess, Path, str]:
    """deploy/deploy-felix.sh sim <HEAD> in a sandbox: a repo to deploy, ~/deploy with the twin's sp2-live (a checkout of its own) and an
    optional `sim` symlink, shims for uv (the X2 check answers fresh_rc), launchctl (`print` says installed), curl (answers the new sha or
    nothing). Returns (result, deploy dir, the new sha12). Nothing is loaded into launchd; the calls are in tmp/calls."""
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@t")
    repo, deploys = tmp / "repo", tmp / "deploy"
    (repo / "web/assets").mkdir(parents=True)
    (repo / "web/assets/rig.json").write_text("{}")
    subprocess.run([*git, "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "-C", str(repo), "add", "-A"], check=True)
    subprocess.run([*git, "-C", str(repo), "commit", "-qm", "the commit to deploy"], check=True)
    subprocess.run([*git, "-C", str(repo), "remote", "add", "origin", str(repo)], check=True)
    sha12 = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    deploys.mkdir()
    if live:
        twin = deploys / "sp2-live"
        (twin / "web/assets").mkdir(parents=True)
        (twin / "web/assets/rig.json").write_text("{}")
        subprocess.run([*git, "init", "-q", str(twin)], check=True)
        subprocess.run([*git, "-C", str(twin), "add", "-A"], check=True)
        subprocess.run([*git, "-C", str(twin), "commit", "-qm", "the twin's checkout"], check=True)
    if link:
        (deploys / "sim").symlink_to(link)
    uv = ('case "$1" in sync) exit 0;; esac\n'
          f'case "$*" in *assetsfresh*) echo "stale assets (check: contacts): fixture" >&2; exit {fresh_rc};; esac\n'
          'case "$*" in *" -c "*) exit 0;; *--check*) echo \'{"ok": true}\'; exit 0;; *host.paths*) echo http://127.0.0.1:9; exit 0;; esac\n'
          'exit 0')
    lc = f'case "$1" in print) exit {0 if installed else 1};; esac\nexit 0'
    curl = f"echo '{{\"sha\": \"{sha12}\"}}'" if answers else "exit 7"
    env = {**shims(tmp, uv=uv, launchctl=lc, curl=curl), "HOME": str(tmp), "SP2_STATE_DIR": str(tmp / "state"),
           "SP2_DEPLOY_DIR": str(deploys), "SP2_REPO": str(repo), "SP2_DEPLOY_LOCKED": "1", "SP2_POLL_S": "1"}
    r = subprocess.run(["sh", str(DEPLOY / "deploy-felix.sh"), "sim", "HEAD"], env=env, capture_output=True, text=True, timeout=120, cwd=repo)
    return r, deploys, sha12


def log_lines(tmp: Path) -> list[dict]:
    import json  # noqa: PLC0415
    return [json.loads(ln) for ln in (tmp / "state/deploy.log").read_text().splitlines()]


def test_first_deploy_failure_rolls_back_to_the_twins_checkout(tmp_path):
    r, deploys, sha12 = felix_deploy(tmp_path)
    assert r.returncode == 6, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == "sp2-live"  # the switch went back: the twin's checkout serves again
    assert "kickstart -k gui/" in (tmp_path / "calls").read_text()
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "rolled_back" and last["to"] == "sp2-live" and last["prev"] == subprocess.run(
        ["git", "-C", str(deploys / "sp2-live"), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True).stdout.strip()


def test_first_deploy_with_nothing_before_stops_the_failed_version(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, live=False)
    assert r.returncode == 6, r.stdout + r.stderr
    assert "bootout gui/" in (tmp_path / "calls").read_text()  # no version to go back to: the failed one is stopped, not left serving
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "rolled_back" and last["to"] == "none"


def test_a_switch_whose_rollback_target_is_gone_is_refused_before_it(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, link="sp2-gone")
    assert r.returncode == 2 and "is gone" in r.stdout, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == "sp2-gone"  # nothing switched
    calls = (tmp_path / "calls").read_text()
    assert "kickstart" not in calls and "bootout" not in calls
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "refused" and last["gate"]["code"] == "no_rollback_target"


def test_stale_assets_stop_the_deploy_before_the_switch(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, fresh_rc=1)
    assert r.returncode == 4 and "stale assets" in r.stdout, r.stdout + r.stderr
    assert not (deploys / "sim").exists() and "kickstart" not in (tmp_path / "calls").read_text()


def test_a_deploy_that_answers_goes_live(tmp_path):
    r, deploys, sha12 = felix_deploy(tmp_path, answers=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == f"sp2-{sha12}"
    assert log_lines(tmp_path)[-1]["phase"] == "live"


def _lanewatch_env(tmp: Path) -> dict:
    loaded = tmp / "loaded"
    lc = f'case "$1" in print) [ -e {loaded} ] ;; bootstrap) : > {loaded} ;; bootout) rm -f {loaded} ;; esac'
    return {**shims(tmp, launchctl=lc), "HOME": str(tmp), "SP2_STATE_DIR": str(tmp / "s")}


def _run_install(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", str(DEPLOY / "install.sh"), "lanewatch", *args], env=env, capture_output=True, text=True, timeout=60)


def _adhoc(tmp: Path, argv: list[str]) -> subprocess.Popen:
    """A stand-in for an ad hoc watchdog: a shell whose command line is argv (the pid file names it)."""
    (tmp / "tmp/sp2").mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen(["sh", "-c", "sleep 120; :", *argv])  # two commands: the shell stays, and its command line keeps argv
    (tmp / "tmp/sp2/lanewatch.pid").write_text(str(p.pid))
    threading.Thread(target=p.wait, daemon=True).start()  # reaped once it dies: in production launchd reaps the ad hoc one
    return p


def test_install_lanewatch_retires_the_ad_hoc_watchdog_and_loads_the_service(tmp_path):
    env = _lanewatch_env(tmp_path)
    adhoc = _adhoc(tmp_path, ["lanewatch.sh"])  # its command line names lanewatch.sh, as the ad hoc one's does
    try:
        r = _run_install(env, "status")
        assert r.returncode == 0 and "installed: no" in r.stdout and "loaded: no" in r.stdout, r.stdout
        r = _run_install(env)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "is retired" in r.stdout
        assert adhoc.wait(timeout=15) is not None  # the ad hoc one is gone
        dest = tmp_path / "Library/LaunchAgents/com.stewart2.lanewatch.plist"
        p = plistlib.loads(dest.read_bytes())
        assert p["Label"] == "com.stewart2.lanewatch"
        assert p["ProgramArguments"][1] == f"{tmp_path}/deploy/real/tools/lanewatch.sh"
        assert p["EnvironmentVariables"]["SP2_LANEWATCH_DIR"] == f"{tmp_path}/tmp/sp2"
        assert (tmp_path / "tmp/sp2").is_dir()
        r = _run_install(env, "status")
        assert "installed:" in r.stdout and "loaded: yes" in r.stdout, r.stdout
        assert "bootstrap" in (tmp_path / "calls").read_text()
    finally:
        adhoc.kill()
        adhoc.wait()


def test_install_lanewatch_never_kills_a_pid_that_is_not_a_lanewatch(tmp_path):
    """The pid file can outlive its process and the pid be reused: a process whose command line does not name lanewatch.sh is left alone."""
    env = _lanewatch_env(tmp_path)
    other = _adhoc(tmp_path, ["unrelated-job"])
    try:
        r = _run_install(env)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "is retired" not in r.stdout
        assert other.poll() is None  # still running
    finally:
        other.kill()
        other.wait()


def test_uninstall_lanewatch_restores_the_lane_jobs_it_leaves_demoted(tmp_path):
    """After the watchdog is unloaded, every lane job tree goes back to normal QoS (taskpolicy -B -p): nothing is left throttled."""
    env = _lanewatch_env(tmp_path)
    tp = tmp_path / "taskpolicy"
    tp.write_text('#!/bin/sh\necho "$@" >>"$FAKE_TP_LOG"\n')
    tp.chmod(0o755)
    env = {**env, "SP2_LANEWATCH_TASKPOLICY": str(tp), "FAKE_TP_LOG": str(tmp_path / "tp.log")}
    job = subprocess.Popen(["sh", "-c", "sleep 120; :", f"/tmp/sp2-run-uninstall-{os.getpid()}-{id(tp)}"])
    threading.Thread(target=job.wait, daemon=True).start()
    try:
        assert _run_install(env).returncode == 0
        r = _run_install(env, "--uninstall")
        assert r.returncode == 0, r.stdout + r.stderr
        calls = (tmp_path / "tp.log").read_text()
        assert f"-B -p {job.pid}" in calls, calls
        assert job.poll() is None  # restored, not stopped
        assert not (tmp_path / "Library/LaunchAgents/com.stewart2.lanewatch.plist").exists()
    finally:
        job.kill()

