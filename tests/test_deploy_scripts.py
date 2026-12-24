"""deploy/: the plists render and lint; sp2-host.sh waits for its address and execs with the service's environment; deploy/install.sh
refuses real when the gate does; deploy-felix.sh never kickstarts a non-sim service without the gate just before. Shell tools run
against PATH shims (ifconfig, uv, launchctl): nothing is loaded into launchd, nothing is started."""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests.deploy_harness import harvest, ops_sh, shims

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
SERVICES = ("sim", "real", "camd", "backup")


def render(svc: str, home: str = "/Users/someone") -> str:
    return (
        (DEPLOY / "launchd" / f"com.stewart2.{svc}.plist.in").read_text().replace("@HOME@", home).replace("@SVC@", svc)
    )


def lint(text: str) -> dict:
    """The plist, if macOS takes it: `plutil -lint` refuses what plistlib does, and two things plistlib reads past: a second root, and text beside the values."""
    root = ElementTree.fromstring(text)
    stray = [e.tag for e in root.iter() if (e.tail or "").strip() or (len(e) and (e.text or "").strip())]
    assert len(root) == 1 and not stray, stray
    return plistlib.loads(text.encode())


def test_plist_templates_render_and_lint(tmp_path):
    for svc in SERVICES:
        text = render(svc)
        assert "@HOME@" not in text and "@SVC@" not in text, svc
        p = lint(text)
        assert p["Label"] == f"com.stewart2.{svc}"
        if svc == "backup":
            assert (
                p["ProgramArguments"][:4] == ["/Users/someone/.local/bin/uv", "run", "--no-project", "/bin/bash"]
                and not p["RunAtLoad"]
            )
            assert p["StartCalendarInterval"] == [
                {"Hour": h, "Minute": 20} for h in range(0, 24, 4)
            ]  # every 4 h: a dead run's raw segments reach the drive within hours (#492)
        else:
            assert p["ProgramArguments"] == ["/bin/sh", f"/Users/someone/deploy/{svc}/deploy/sp2-host.sh", svc]
            assert p["KeepAlive"] == {"SuccessfulExit": False} and p["ExitTimeOut"] == 60 and p["RunAtLoad"]
            assert p["ThrottleInterval"] == (30 if svc == "real" else 10)
            assert p["StandardErrorPath"] == f"/Users/someone/sp2-state/logs/{svc}.err.log"


@pytest.mark.parametrize(
    "bad", ["</dict>\n<dict/>", "stray</dict>", "</dict>stray", "<key>Z</key></dict>", "<string>a & b</string></dict>"]
)
def test_a_plist_that_macos_refuses_is_refused(bad):
    """Each of these fails `plutil -lint` (checked on macOS, 12-25)."""
    good = render("sim")
    with pytest.raises((AssertionError, ValueError, SyntaxError)):
        lint(bad.join(good.rsplit("</dict>", 1)))


def host_env(tmp: Path, svc: str, lines: str, **scripts: str) -> dict:
    state = tmp / "state"
    (state / "env").mkdir(parents=True)
    # the knobs go in the env file: service-host.sh drops the caller's SP2_* (hwc's ops_service_env: launchd gives a service none)
    (state / "env" / f"{svc}.env").write_text(lines + "SP2_WAIT_S=1\n")
    return {**shims(tmp, **scripts), "SP2_STATE_DIR": str(state)}


UV_RECORD = (
    'env | grep "^SP2_" > "$(dirname "$0")/../uv-env"; for a in "$@"; do echo "$a"; done > "$(dirname "$0")/../uv-argv"'
)


def test_sp2_host_waits_for_address(tmp_path):
    env = host_env(tmp_path, "sim", "SP2_MACHINE=emu\n", ifconfig="echo 'inet 10.0.0.2 netmask 0xff'", uv=UV_RECORD)
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "sim"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 75 and "100.118.39.104 is not up" in r.stderr
    assert not (tmp_path / "uv-argv").exists()


def test_sp2_host_execs_with_env(tmp_path):
    up = "echo 'inet 100.118.39.104 netmask 0xffffffff'"
    env = host_env(tmp_path, "real", "SP2_MACHINE=real:/dev/x\nSP2_RIG=platform\n", ifconfig=up, uv=UV_RECORD)
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "real"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    argv = (tmp_path / "uv-argv").read_text().split()
    assert argv[:7] == ["run", "--frozen", "python", "-m", "host.server", "8731", "100.118.39.104"]
    assert (
        argv[7:9] == ["--machine", "real:/dev/x"] and argv[9] == "--log"
    )  # (the rig rides in the environment: host.server has no --rig)
    assert argv[10].startswith(str(tmp_path / "state" / "links" / "link-")) and argv[10].endswith(".jsonl")
    envs = (tmp_path / "uv-env").read_text()
    assert (
        "SP2_RIG=platform" in envs
        and "SP2_SERVICE=real" in envs
        and "SP2_ALLOW=100.79.106.79" in envs
        and f"SP2_STATE_DIR={tmp_path / 'state'}" in envs
    )
    assert f"SP2_ROUTINES_DIR={tmp_path / 'state' / 'routines'}\n" in envs


def hub_argv(tmp: Path, state: Path) -> list[str]:
    """The host.server arguments the service shell ran, without the `--log` every hub gets: it names a file in that hub's own `state`."""
    argv = (tmp / "uv-argv").read_text().split()[5:]
    assert (
        argv[-2] == "--log" and Path(argv[-1]).parent == state / "links" and Path(argv[-1]).name.startswith("link-")
    ), argv
    return argv[:-2]


def test_sp2_host_sim_logs_in_its_own_state_and_rotates(tmp_path):
    env = host_env(
        tmp_path,
        "sim",
        "SP2_MACHINE=emu\nSP2_LOG_MAX_MB=0\n",
        ifconfig="echo 'inet 100.118.39.104 netmask 0xffffffff'",
        uv=UV_RECORD,
    )
    logs = tmp_path / "state" / "logs"
    logs.mkdir()
    (logs / "sim.err.log").write_bytes(b"x" * 2048)
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "sim"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert hub_argv(tmp_path, tmp_path / "state" / "sim") == ["8730", "100.118.39.104", "--machine", "emu"]
    assert (logs / "sim.err.log").stat().st_size == 0 and (logs / "sim.err.log.1").stat().st_size == 2048
    envs = (
        tmp_path / "uv-env"
    ).read_text()  # its own state, not the real machine's (12-01: SIM's trims wrote the real calibration JSON)
    assert f"SP2_STATE_DIR={tmp_path / 'state' / 'sim'}\n" in envs and (tmp_path / "state" / "sim").is_dir()
    assert (
        f"SP2_ROUTINES_DIR={tmp_path / 'state' / 'routines'}\n" in envs
    )  # ... but the saved routines are the real hub's: one catalogue, whichever hub saved a routine


def test_sp2_host_runs_the_sim_hub_on_the_emulator_with_its_camera(tmp_path):
    """E3: the SIM hub is the C firmware's emulator (SP2_MACHINE=emu, SP2_CAMERA=emu); it keeps its event log like every hub (#1003)."""
    env = host_env(
        tmp_path,
        "sim",
        "SP2_MACHINE=emu\nSP2_CAMERA=emu\n",
        ifconfig="echo 'inet 100.118.39.104 netmask 0xffffffff'",
        uv=UV_RECORD,
    )
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "sim"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert hub_argv(tmp_path, tmp_path / "state" / "sim") == [
        "8730",
        "100.118.39.104",
        "--machine",
        "emu",
        "--camera",
        "emu",
    ]


def test_sp2_host_passes_the_stage_cap_the_env_file_sets_and_none_otherwise(tmp_path):
    """SP2_STAGE_MAX in the env file is --stage-max (host/session/modegate.py: a hub with none opens no stage mode); an env file without it adds no flag."""
    up = "echo 'inet 100.118.39.104 netmask 0xffffffff'"
    for text, want in (("SP2_MACHINE=emu\nSP2_STAGE_MAX=S1\n", ["--stage-max", "S1"]), ("SP2_MACHINE=emu\n", [])):
        d = tmp_path / ("on" if want else "off")
        d.mkdir()
        r = subprocess.run(
            ["sh", str(DEPLOY / "sp2-host.sh"), "sim"],
            env=host_env(d, "sim", text, ifconfig=up, uv=UV_RECORD),
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert r.returncode == 0, r.stderr
        assert hub_argv(d, d / "state" / "sim") == ["8730", "100.118.39.104", "--machine", "emu", *want]


def test_install_refuses_real_when_gate_fails(tmp_path):
    env = {
        **shims(tmp_path, uv="exit 2", launchctl="exit 0", plutil="exit 0"),
        "HOME": str(tmp_path),
        "SP2_STATE_DIR": str(tmp_path / "s"),
    }
    r = subprocess.run(["sh", str(DEPLOY / "install.sh"), "real"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "refuses real" in r.stderr
    calls = (tmp_path / "calls").read_text()
    assert "launchctl" not in calls and not (tmp_path / "Library").exists()


def test_install_renders_bootstraps_and_is_idempotent(tmp_path):
    loaded = tmp_path / "loaded"
    lc = f'case "$1" in print) [ -e {loaded} ] ;; bootstrap) : > {loaded} ;; esac'
    env = {**shims(tmp_path, launchctl=lc), "HOME": str(tmp_path), "SP2_STATE_DIR": str(tmp_path / "s")}
    if sys.platform != "darwin":
        env = {
            **shims(tmp_path, launchctl=lc, plutil="exit 0"),
            "HOME": str(tmp_path),
            "SP2_STATE_DIR": str(tmp_path / "s"),
        }
    run = lambda *a: subprocess.run(
        ["sh", str(DEPLOY / "install.sh"), *a], env=env, capture_output=True, text=True, timeout=30
    )
    r = run("sim")
    assert r.returncode == 0, r.stderr
    dest = tmp_path / "Library/LaunchAgents/com.stewart2.sim.plist"
    assert dest.read_text() == render("sim", str(tmp_path)) and (tmp_path / "s/logs").is_dir()
    assert "nothing to do" in run("sim").stdout
    assert run("sim", "--uninstall").returncode == 0 and not dest.exists() and list((tmp_path / "s/legacy").iterdir())


def test_deploy_script_never_kickstarts_real_without_gate():
    lines = (Path(ops_sh()) / "deploy.sh").read_text().splitlines()
    kicks = [i for i, ln in enumerate(lines) if "launchctl kickstart" in ln and not ln.lstrip().startswith("#")]
    gates = [i for i, ln in enumerate(lines) if ln.strip() == 'gate "$staging"']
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


def test_script_names_come_from_the_endpoint_table(tmp_path):
    """The deploy scripts' names are ops.json's (services with a launchd label; deploy/install.sh adds its jobs). An unknown name is
    usage (64) listing them, and a name holding a | matches nothing."""
    # (this checkout's table: a lane job inherits HWC_OPS_FILE from the main checkout's tools/plat.sh, whose table may differ)
    env = {**os.environ, "HOME": str(tmp_path), "HWC_OPS_FILE": str(DEPLOY / "ops.json")}
    for script, args, names in (
        ("deploy-felix.sh", ["bogus", "main"], "hwc ops deploy sim|real|camd"),
        ("sp2-host.sh", ["bogus"], "sh service-host.sh sim|real|camd"),
        ("install.sh", ["bogus"], "hwc ops install sim|real|camd|backup|resume"),
    ):
        r = subprocess.run(["sh", str(DEPLOY / script), *args], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 64 and f"usage: {names}" in r.stderr, (script, r.stderr)
    lib = f'. "{ops_sh()}/ops-lib.sh"; '
    tenv = {**os.environ, "HWC_OPS_FILE": str(DEPLOY / "ops.json")}
    got = {
        fn: subprocess.run(
            ["sh", "-c", f"{lib}{fn}"], env=tenv, capture_output=True, text=True, check=True
        ).stdout.strip()
        for fn in ("ops_services", "ops_jobs")
    }
    assert got == {"ops_services": "sim|real|camd", "ops_jobs": "backup|resume"}, got
    has = subprocess.run(
        ["sh", "-c", f'{lib}ops_has "sim|real" "sim|real"; echo $?; ops_has "sim|real" real; echo $?'],
        env=tenv,
        capture_output=True,
        text=True,
    )
    assert has.stdout.split() == ["1", "0"], has


def test_harvest_refuses_stale(tmp_path):
    r, dep = harvest(tmp_path, "motion_space.json  stale: rig.json", rc=1)
    assert r.returncode == 4 and "stale" in r.stderr and not (tmp_path / "s/deploy.log").exists()


def test_harvest_refuses_a_stale_verdict_with_no_words(tmp_path):
    r, _ = harvest(tmp_path, "", rc=1)
    assert r.returncode == 4 and "without output" in r.stderr and not (tmp_path / "s/deploy.log").exists()


def test_harvest_a_crashed_judge_is_not_a_stale_product(tmp_path):
    """Exit 4 tells the user to rebuild the assets for an hour; a crash of the judge (exit 2) is not that, so harvest exits 1."""
    r, _ = harvest(tmp_path, "Traceback (most recent call last): boom", rc=2)
    assert r.returncode == 1 and "not a stale product" in r.stderr and not (tmp_path / "s/deploy.log").exists()


def test_harvest_asks_only_assetsfresh(tmp_path):
    r, _ = harvest(tmp_path, "")
    assert r.returncode == 0, r.stderr
    assert "uv run --frozen python -m source.assetsfresh" in (tmp_path / "calls").read_text()


def test_harvest_clones_and_logs(tmp_path):
    r, dep = harvest(tmp_path, "")
    assert r.returncode == 0, r.stderr
    assert (dep / "web/assets/rig.json").exists() and (dep / "cad/out").is_dir()
    assert '"assets":"harvested"' in (tmp_path / "s/deploy.log").read_text()


def test_harvest_copies_the_files_behind_a_lanes_links(tmp_path):
    """A felix-run lane dir links web/assets and cad/out to the main checkout's (11-30): cloning the links made the deploy serve
    the main checkout's assets, whatever they became, and git saw the links as untracked (web/assets/ ignores a directory only)."""
    r, dep = harvest(tmp_path, "", linked=True)
    assert r.returncode == 0, r.stderr
    for d in ("web/assets", "cad/out"):
        assert (dep / d).is_dir() and not (dep / d).is_symlink(), d
    assert (dep / "web/assets/rig.json").read_text() == "{}"


def test_deploy_runs_on_felix_only(tmp_path):
    """Run on oscar (11-30) it made ~/deploy there and built the assets on oscar's lane: it refuses any Mac but felix, saying how."""
    env = {
        **shims(tmp_path),
        "SP2_STATE_DIR": str(tmp_path / "s"),
        "SP2_DEPLOY_DIR": str(tmp_path / "deploy"),
        "HWC_DEPLOY_LOCKED": "1",
        "SP2_PLAT_MACHINE": "oscar",
    }
    r = subprocess.run(
        ["sh", str(DEPLOY / "deploy-felix.sh"), "sim", "main"], env=env, capture_output=True, text=True, timeout=30
    )
    assert r.returncode == 64 and "runs on felix, this is oscar" in r.stderr and not (tmp_path / "deploy").exists()


CACHES = 'env | grep -E "^(UV_CACHE_DIR|UV_LINK_MODE|PIP_CACHE_DIR|npm_config_cache|GOMODCACHE|HOMEBREW_CACHE)=" > "$(dirname "$0")/../uv-caches"; exit 0'


def test_a_service_never_runs_on_a_cache_on_a_removable_volume(tmp_path):
    """#438: felix's interactive shell moves uv's cache to /Volumes/SSD-SCRATCH (its shell profile) and Terminal.app's camd.command inherits it;
    macOS then asks Terminal for "Removable Volumes" and `uv run` waits for a click nobody at the clamshell Mac gives (3 h, no listener, no log)."""
    env = host_env(
        tmp_path, "camd", "# camd: no machine\n", ifconfig="echo 'inet 127.0.0.1 netmask 0xff000000'", uv=CACHES
    )
    env.update(
        UV_CACHE_DIR="/Volumes/SSD-SCRATCH/cache/uv",
        PIP_CACHE_DIR="/Volumes/SSD-SCRATCH/cache/pip",
        GOMODCACHE="/Volumes/SSD-SCRATCH/cache/go-mod",
    )
    env.update(
        npm_config_cache="/Volumes/SSD-SCRATCH/cache/npm",
        HOMEBREW_CACHE="/Volumes/SSD-SCRATCH/cache/homebrew",
        UV_LINK_MODE="copy",
    )
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "camd"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert (
        tmp_path / "uv-caches"
    ).read_text() == "UV_LINK_MODE=copy\n"  # (only the volume's paths go; a link mode is no path)
    other = tmp_path / "other"
    other.mkdir()
    env = host_env(
        other, "camd", "# camd: no machine\n", ifconfig="echo 'inet 127.0.0.1 netmask 0xff000000'", uv=CACHES
    )
    env["UV_CACHE_DIR"] = "/Users/someone/.cache/uv"  # a cache on the internal disk is the caller's choice and stays
    assert (
        subprocess.run(
            ["sh", str(DEPLOY / "sp2-host.sh"), "camd"], env=env, capture_output=True, text=True, timeout=30
        ).returncode
        == 0
    )
    assert (other / "uv-caches").read_text() == "UV_CACHE_DIR=/Users/someone/.cache/uv\n"


def test_camd_command_logs_the_real_exit_status_and_keeps_stderr_for_the_crash_report(tmp_path):
    """#438: the loop wrote "camd exited 0" for a status-2 crash (`$?` read after the echo's "$(date)"), and the crash's stderr went to
    camd.out.log, so the filed report's log (camd.err.log) was empty. Run as `zsh <file>` (no login shell: its path_helper would reorder the shims)."""
    home = tmp_path / "home"
    (home / "deploy" / "sp2-abc123456789" / "deploy").mkdir(parents=True)
    (home / "deploy" / "real").symlink_to("sp2-abc123456789")
    (home / "deploy" / "sp2-abc123456789" / "deploy" / "sp2-host.sh").write_text(
        "echo started\necho 'boom: usage' >&2\nexit 2\n"
    )
    (home / "sp2-state" / "logs").mkdir(parents=True)
    env = shims(tmp_path, lsof="exit 1", sleep='kill -TERM "$PPID"')  # (nothing listens; the first sleep ends the loop)
    env["HOME"] = str(home)
    subprocess.run(["zsh", str(DEPLOY / "camd.command")], env=env, capture_output=True, text=True, timeout=30)
    logs = home / "sp2-state" / "logs"
    assert "camd start (sp2-abc123456789)" in (logs / "camd.out.log").read_text()
    assert (
        "started" in (logs / "camd.out.log").read_text()
        and "camd exited 2; again in 5 s" in (logs / "camd.out.log").read_text()
    )
    assert (logs / "camd.err.log").read_text() == "boom: usage\n"


def test_the_rtcore_daemon_ships_before_any_asset_decision():
    """#1285 (Boss 12-17): a deploy-build builds and ships the commit's daemon before it judges, repairs, builds or keeps the asset set,
    so the fresh, repaired and rebuilt paths all reach the ship and no early exit skips it. One ship call, in the sha's worktree, before
    the first asset step, with no exit 0 between the worktree and the ship."""
    text = (DEPLOY / "build-assets.sh").read_text()
    ship = "build-rtcore.sh --ship"
    assert text.count(ship) == 1, "one ship call: a second copy is a second place to skip it"
    worktree = text.index('worktree add -q --detach "$dir" "$sha"')
    at = text.index(ship)
    assert worktree < at < text.index("assets-pull.sh local"), (
        "the daemon is built in the sha's worktree, before any asset decision"
    )
    assert "exit 0" not in text[worktree:at], "no exit 0 between the worktree and the daemon"
