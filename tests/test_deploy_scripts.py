"""deploy/: the plists render and lint; sp2-host.sh waits for its address and execs with the service's environment; install.sh
refuses real when the gate does; deploy-felix.sh never kickstarts a non-sim service without the gate just before. Shell tools run
against PATH shims (ifconfig, uv, launchctl): nothing is loaded into launchd, nothing is started."""

import os
import plistlib
import re
import shutil
import subprocess
import sys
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


@pytest.mark.needs_host("macos", "plutil -lint is macOS's: the rendered plists must lint there")
def test_plist_templates_lint_with_plutil(tmp_path):
    for svc in SERVICES:
        f = tmp_path / f"{svc}.plist"
        f.write_text(render(svc))
        assert subprocess.run(["plutil", "-lint", str(f)], capture_output=True).returncode == 0, svc


def shims(tmp: Path, **scripts: str) -> dict:
    """PATH with these commands first (each a sh script body); every call is appended to tmp/calls."""
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    for name, body in scripts.items():
        f = b / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> {tmp}/calls\n{body}\n')
        f.chmod(0o755)
        parsed = subprocess.run(["sh", "-n", str(f)], capture_output=True, text=True)  # a stub that does not parse fails here, not as a deploy's exit code
        if parsed.returncode != 0:
            raise AssertionError(f"stub {name} does not parse: {parsed.stderr.strip()}")
    return {**os.environ, "PATH": f"{b}:{os.environ['PATH']}"}


def host_env(tmp: Path, svc: str, lines: str, **scripts: str) -> dict:
    state = tmp / "state"
    (state / "env").mkdir(parents=True)
    # the knobs go in the env file: sp2-host.sh drops the caller's SP2_* (deploy/svc-env.sh: launchd gives a service none)
    (state / "env" / f"{svc}.env").write_text(lines + "SP2_WAIT_S=1\n")
    return {**shims(tmp, **scripts), "SP2_STATE_DIR": str(state)}


UV_RECORD = 'env | grep "^SP2_" > "$(dirname "$0")/../uv-env"; for a in "$@"; do echo "$a"; done > "$(dirname "$0")/../uv-argv"'


def test_sp2_host_waits_for_address(tmp_path):
    env = host_env(tmp_path, "sim", "SP2_MACHINE=emu\n", ifconfig="echo 'inet 10.0.0.2 netmask 0xff'", uv=UV_RECORD)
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
    assert argv[7:9] == ["--machine", "real:/dev/x"] and argv[9] == "--log"  # (the rig rides in the environment: host.server has no --rig)
    assert argv[10].startswith(str(tmp_path / "state" / "links" / "link-")) and argv[10].endswith(".jsonl")
    envs = (tmp_path / "uv-env").read_text()
    assert "SP2_RIG=crank-level" in envs and "SP2_SERVICE=real" in envs and "SP2_ALLOW=100.79.106.79" in envs and f"SP2_STATE_DIR={tmp_path / 'state'}" in envs


def test_sp2_host_sim_has_no_log_and_rotates(tmp_path):
    env = host_env(tmp_path, "sim", "SP2_MACHINE=emu\nSP2_LOG_MAX_MB=0\n", ifconfig="echo 'inet 100.118.39.104 netmask 0xffffffff'", uv=UV_RECORD)
    logs = tmp_path / "state" / "logs"
    logs.mkdir()
    (logs / "sim.err.log").write_bytes(b"x" * 2048)
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "sim"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "uv-argv").read_text().split()[5:] == ["8730", "100.118.39.104", "--machine", "emu"]
    assert (logs / "sim.err.log").stat().st_size == 0 and (logs / "sim.err.log.1").stat().st_size == 2048
    envs = (tmp_path / "uv-env").read_text()  # its own state, not the real machine's (12-01: SIM's trims wrote the real calibration JSON)
    assert f"SP2_STATE_DIR={tmp_path / 'state' / 'sim'}\n" in envs and (tmp_path / "state" / "sim").is_dir()


def test_sp2_host_runs_the_sim_hub_on_the_emulator_with_its_camera_and_no_link_log(tmp_path):
    """E3: the SIM hub is the C firmware's emulator (SP2_MACHINE=emu, SP2_CAMERA=emu); its run is reproduced, not logged."""
    env = host_env(tmp_path, "sim", "SP2_MACHINE=emu\nSP2_CAMERA=emu\n", ifconfig="echo 'inet 100.118.39.104 netmask 0xffffffff'", uv=UV_RECORD)
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "sim"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "uv-argv").read_text().split()[5:] == ["8730", "100.118.39.104", "--machine", "emu", "--camera", "emu"]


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
    run = lambda *a: subprocess.run(["sh", str(DEPLOY / "install.sh"), *a], env=env, capture_output=True, text=True, timeout=30)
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


def test_script_names_come_from_the_endpoint_table(tmp_path):
    """The deploy scripts' names are endpoints.json's (services with a launchd label; install.sh adds its jobs). An unknown name is
    usage (64) listing them, and a name holding a | matches nothing."""
    env = {**os.environ, "HOME": str(tmp_path)}
    for script, args, names in (
        ("deploy-felix.sh", ["bogus", "main"], "sim|real|camd"),
        ("sp2-host.sh", ["bogus"], "sim|real|camd"),
        ("install.sh", ["bogus"], "sim|real|camd|backup|lanewatch|resume"),
    ):
        r = subprocess.run(["sh", str(DEPLOY / script), *args], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 64 and f"usage: sh deploy/{script} {names}" in r.stderr, (script, r.stderr)
    lib = f'. "{DEPLOY}/endpoints.sh"; '
    table = str(DEPLOY / "endpoints.json")
    got = {fn: subprocess.run(["sh", "-c", f'{lib}{fn} "{table}"'], capture_output=True, text=True, check=True).stdout.strip() for fn in ("sp2_services", "sp2_jobs")}
    assert got == {"sp2_services": "sim|real|camd", "sp2_jobs": "backup|lanewatch|resume"}, got
    has = subprocess.run(["sh", "-c", f'{lib}sp2_has "sim|real" "sim|real"; echo $?; sp2_has "sim|real" real; echo $?'], capture_output=True, text=True)
    assert has.stdout.split() == ["1", "0"], has


def harvest(tmp: Path, out: str = "", rc: int = 0, linked: bool = False):
    """out, rc: what source.assetsfresh answers (its stderr and exit code). linked: the lane's build products are links to another checkout's (a felix-run lane dir links the main checkout's)."""
    lane, dep = tmp / "lane", tmp / "deploy" / "sp2-abcdef123456"
    src = tmp / "main" if linked else lane
    (src / "web/assets").mkdir(parents=True)
    (src / "web/assets/rig.json").write_text("{}")
    (src / "cad/out").mkdir(parents=True)
    if linked:
        (lane / "web").mkdir(parents=True)
        (lane / "cad").mkdir()
        (lane / "web/assets").symlink_to(src / "web/assets")
        (lane / "cad/out").symlink_to(src / "cad/out")
    (dep / "web").mkdir(parents=True)
    (dep / "cad").mkdir()
    uv = f"case \"$*\" in *assetsfresh*) echo '{out}' >&2; exit {rc};; esac\nexit 0"
    env = {**shims(tmp, uv=uv), "SP2_STATE_DIR": str(tmp / "s"), "SP2_DEPLOY_DIR": str(tmp / "deploy")}
    return subprocess.run(["sh", str(DEPLOY / "harvest-assets.sh"), str(lane), "abcdef123456"], env=env, capture_output=True, text=True, timeout=30), dep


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


def test_harvest_and_deploy_refuse_the_same_stale_assets(tmp_path):
    """Behaviour, not text: when source.assetsfresh says stale, harvest and the deploy both refuse with exit 4."""
    (tmp_path / "h").mkdir()
    (tmp_path / "d").mkdir()
    r_harvest, _ = harvest(tmp_path / "h", "motion_space.json  stale: rig.json", rc=1)
    r_deploy, deploys, _ = felix_deploy(tmp_path / "d", fresh_rc=1, fresh_msg="motion_space.json  stale: rig.json")
    assert r_harvest.returncode == 4 and r_deploy.returncode == 4, (r_harvest.stderr, r_deploy.stdout)
    assert not (deploys / "sim").exists()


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


def _twin_checkout(twin: Path, git: tuple[str, ...]) -> None:
    """The twin's sp2-live: a checkout of its own with built products."""
    (twin / "web/assets").mkdir(parents=True)
    (twin / "web/assets/rig.json").write_text("{}")
    subprocess.run([*git, "init", "-q", str(twin)], check=True)
    subprocess.run([*git, "-C", str(twin), "add", "-A"], check=True)
    subprocess.run([*git, "-C", str(twin), "commit", "-qm", "the twin's checkout"], check=True)


def _bare_remote(tmp: Path, git: tuple[str, ...], reject_push: bool) -> Path:
    """A bare remote: the deploy's tag push lands there (reject_push: its hook refuses every push)."""
    origin = tmp / "origin.git"
    subprocess.run([*git, "init", "-q", "--bare", str(origin)], check=True)
    if reject_push:
        hook = origin / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\necho refused by the test remote >&2\nexit 1\n")
        hook.chmod(0o755)
    return origin


def felix_deploy(
    tmp: Path,
    *,
    svc: str = "sim",
    installed: bool = True,
    live: bool = True,
    link: str | None = None,
    fresh_rc: int = 0,
    answers: bool | str = False,
    fresh_msg: str = "stale assets (check: contacts): fixture",
    env_file: str | None = "SP2_MACHINE=emu\n",
    dirty: bool = False,
    args: tuple[str, ...] = (),
    reject_push: bool = False,
    prev_answers: bool = False,
) -> tuple[subprocess.CompletedProcess, Path, str]:
    """deploy/deploy-felix.sh <svc> <HEAD> *args in a sandbox: a repo to deploy, ~/deploy with the twin's sp2-live (a checkout of its own) and
    an optional `<svc>` symlink, shims for uv (the stale-assets check answers fresh_rc; `dirty` leaves a stray file in the staged checkout), launchctl
    (`print` says installed), curl (answers the new sha, or `answers` when it is a sha string, or nothing, on the path the service's probe names:
    the sim hub's /api/deploy and the poll both; camd's /status only, so a camd poll of /api/deploy finds nothing). Returns (result, deploy dir, the new sha12). Nothing is loaded into launchd; the calls are in tmp/calls."""
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@t")
    repo, deploys = tmp / "repo", tmp / "deploy"
    (repo / "web/assets").mkdir(parents=True)
    (repo / "web/assets/rig.json").write_text("{}")
    (repo / "deploy").mkdir()  # the staged checkout has the deploy tools it runs: the environment helper and the endpoint table
    for f in ("svc-env.sh", "endpoints.json"):
        shutil.copy(DEPLOY / f, repo / "deploy" / f)
    subprocess.run([*git, "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "-C", str(repo), "add", "-A"], check=True)
    subprocess.run([*git, "-C", str(repo), "commit", "-qm", "the commit to deploy"], check=True)
    subprocess.run([*git, "-C", str(repo), "remote", "add", "origin", str(_bare_remote(tmp, git, reject_push))], check=True)
    sha12 = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    deploys.mkdir()
    if live:
        _twin_checkout(deploys / "sp2-live", git)
    if link:
        (deploys / svc).symlink_to(link)
    if env_file is not None and not (tmp / f"state/env/{svc}.env").exists():  # the service's environment file (sp2-host.sh needs it)
        (tmp / "state/env").mkdir(parents=True, exist_ok=True)
        (tmp / f"state/env/{svc}.env").write_text(env_file)
    stray = 'echo stray > "$PWD/stray.txt"' if dirty else ":"  # an untracked file in the staged checkout: git status is not clean
    uv = (
        f'case "$1" in sync) {stray}; exit 0;; esac\n'
        f"case \"$*\" in *assetsfresh*) echo '{fresh_msg}' >&2; exit {fresh_rc};; esac\n"
        'case "$*" in *" -c "*) exit 0;; *core.paths*) echo http://127.0.0.1:9; exit 0;; esac\n'
        f'case "$*" in *--check*) echo "rig=$SP2_RIG machine=$SP2_MACHINE camera=$SP2_CAMERA state=$SP2_STATE_DIR" > {tmp}/check-env; echo \'{{"ok": true}}\'; exit 0;; esac\n'
        "exit 0"
    )
    lc = f'case "$1" in print) exit {0 if installed else 1};; esac\nexit 0'
    answer = sha12 if answers is True else answers or None
    probe = "/status" if svc == "camd" else "/api/deploy"  # the path the service answers its sha on (deploy/endpoints.json probe)
    # what answers follows the symlink: the new version while it points at the new checkout (or nowhere: the simsha query), else the previous
    # checkout's HEAD when prev_answers (a rollback that answers), else nothing (a previous version that does not answer)
    new_ans = f"'{answer}'" if answer else "''"
    prev_ans = f'"$(git -C "{deploys}/$cur" rev-parse --short=12 HEAD)"' if prev_answers else "''"
    curl = (
        f'case "$*" in *"{probe}"*) ;; *) exit 7;; esac\n'
        f'cur=$(readlink "{deploys}/{svc}" 2>/dev/null)\n'
        f'case "$cur" in ""|"sp2-{sha12}") s={new_ans};; *) s={prev_ans};; esac\n'
        'test -n "$s" || exit 7\n'
        'echo "{\\"sha\\": \\"$s\\"}"'
    )
    env = {
        **shims(tmp, uv=uv, launchctl=lc, curl=curl),
        "HOME": str(tmp),
        "SP2_STATE_DIR": str(tmp / "state"),
        "SP2_DEPLOY_DIR": str(deploys),
        "SP2_REPO": str(repo),
        "SP2_DEPLOY_LOCKED": "1",
        "SP2_POLL_S": "1",
        "SP2_PLAT_MACHINE": "felix",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    r = subprocess.run(["sh", str(DEPLOY / "deploy-felix.sh"), svc, "HEAD", *args], env=env, capture_output=True, text=True, timeout=120, cwd=repo)
    return r, deploys, sha12


def git_out(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def test_a_live_deploy_tags_the_switch_and_pushes_the_tag(tmp_path):
    """#170: a switch that answers makes an annotated deploy/<UTC>-<sha12> tag on the deployed commit, pushed to origin, and logs its name."""
    r, _, sha12 = felix_deploy(tmp_path, answers=True)
    assert r.returncode == 0, r.stdout + r.stderr
    repo = tmp_path / "repo"
    tags = git_out(repo, "tag", "-l", "deploy/*").split()
    assert len(tags) == 1 and re.fullmatch(rf"deploy/\d{{8}}T\d{{6}}Z-{sha12}", tags[0]), tags
    assert git_out(repo, "cat-file", "-t", tags[0]) == "tag"  # annotated, not a lightweight ref
    assert git_out(repo, "rev-parse", f"{tags[0]}^{{commit}}") == git_out(repo, "rev-parse", "HEAD")
    assert tags[0] in git_out(tmp_path, "--git-dir", str(tmp_path / "origin.git"), "tag", "-l").split()  # pushed
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "live" and last["tag"] == tags[0]
    assert f"tagged {tags[0]}" in r.stdout


def test_a_deploy_that_rolls_back_makes_no_tag(tmp_path):
    r, _, _ = felix_deploy(tmp_path, prev_answers=True)
    assert r.returncode == 6, r.stdout + r.stderr
    assert git_out(tmp_path / "repo", "tag", "-l", "deploy/*") == ""
    assert git_out(tmp_path, "--git-dir", str(tmp_path / "origin.git"), "tag", "-l") == ""


def test_a_refused_tag_push_leaves_the_deploy_live_and_says_so(tmp_path):
    """The switch is live and answered: a tag that cannot be pushed is logged as none and named in the message, exit stays 0."""
    r, deploys, sha12 = felix_deploy(tmp_path, answers=True, reject_push=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == f"sp2-{sha12}"
    assert log_lines(tmp_path)[-1]["phase"] == "live" and log_lines(tmp_path)[-1]["tag"] == "none"
    assert "the tag deploy/" in r.stdout and "was not made or pushed" in r.stdout


def log_lines(tmp: Path) -> list[dict]:
    import json

    return [json.loads(ln) for ln in (tmp / "state/deploy.log").read_text().splitlines()]


def test_first_deploy_failure_rolls_back_to_the_twins_checkout(tmp_path):
    r, deploys, sha12 = felix_deploy(tmp_path, prev_answers=True)  # the twin's checkout answers its own sha: the rollback is live
    assert r.returncode == 6, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == "sp2-live"  # the switch went back: the twin's checkout serves again
    assert "kickstart -k gui/" in (tmp_path / "calls").read_text()
    last = log_lines(tmp_path)[-1]
    assert (
        last["phase"] == "rolled_back"
        and last["to"] == "sp2-live"
        and last["live"] is True
        and last["prev"] == subprocess.run(["git", "-C", str(deploys / "sp2-live"), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True).stdout.strip()
    )


def test_first_deploy_with_nothing_before_stops_the_failed_version(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, live=False)
    assert r.returncode == 6, r.stdout + r.stderr
    assert "bootout gui/" in (tmp_path / "calls").read_text()  # no version to go back to: the failed one is stopped, not left serving
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "rolled_back" and last["to"] == "none" and last["live"] is False


def test_a_rollback_to_a_version_that_does_not_answer_is_not_reported_live(tmp_path):
    """audit-5: the restored version is polled like the new one. The previous checkout does not answer: exit 8, logged live false,
    and the symlink points at it (nothing serves the sha it was asked to)."""
    r, deploys, sha12 = felix_deploy(tmp_path)  # the twin's checkout (prev_answers unset) answers nothing
    assert r.returncode == 8, r.stdout + r.stderr
    assert "does not answer" in r.stdout and "nothing is serving" in r.stdout
    assert os.readlink(deploys / "sim") == "sp2-live"
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "rolled_back" and last["to"] == "sp2-live" and last["live"] is False
    assert git_out(tmp_path / "repo", "tag", "-l", "deploy/*") == ""


def test_a_switch_whose_rollback_target_is_gone_is_refused_before_it(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, link="sp2-gone")
    assert r.returncode == 2 and "is gone" in r.stdout, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == "sp2-gone"  # nothing switched
    calls = (tmp_path / "calls").read_text()
    assert "kickstart" not in calls and "bootout" not in calls
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "refused" and last["gate"]["code"] == "no_rollback_target"


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_stale_assets_stop_the_deploy_before_the_switch(tmp_path, svc):
    r, deploys, _ = felix_deploy(tmp_path, svc=svc, answers=True, fresh_rc=1)
    assert r.returncode == 4 and "stale assets" in r.stdout, r.stdout + r.stderr
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()


def test_the_check_sees_the_environment_the_service_gets(tmp_path):
    """The check runs under the service's environment (deploy/svc-env.sh, as sp2-host.sh reads it): the file's rig, machine and camera;
    a stray echo in the file is not part of a value; the state dir is the one the service would use."""
    (tmp_path / "state/env").mkdir(parents=True)
    (tmp_path / "state/env/sim.env").write_text('export SP2_RIG=crank-level\nexport SP2_MACHINE="real:/dev/x"\nexport SP2_CAMERA=usb:1\necho noise\n')
    felix_deploy(tmp_path, env_file=None)
    assert "--check --machine real:/dev/x --camera usb:1" in (tmp_path / "calls").read_text()
    assert (tmp_path / "check-env").read_text().strip() == f"rig=crank-level machine=real:/dev/x camera=usb:1 state={tmp_path / 'state' / 'sim'}"


def test_a_service_without_its_environment_file_is_refused_before_the_switch(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, env_file=None)
    assert r.returncode == 5 and "no environment for sim" in r.stdout, r.stdout + r.stderr
    assert not (deploys / "sim").exists() and "kickstart" not in (tmp_path / "calls").read_text()


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_an_empty_stale_verdict_still_refuses(tmp_path, svc):
    """A judge that exits 1 with no output is a stale verdict, not a pass."""
    r, deploys, _ = felix_deploy(tmp_path, svc=svc, answers=True, fresh_rc=1, fresh_msg="")
    assert r.returncode == 4 and "without output" in r.stdout, r.stdout + r.stderr
    assert not (deploys / svc).exists()


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_a_crashed_freshness_judge_stops_the_deploy_without_calling_it_stale(tmp_path, svc):
    """A crash (exit 2) is the judge failing, not a stale product: exit 1, nothing switched, the log says it crashed."""
    r, deploys, _ = felix_deploy(tmp_path, svc=svc, answers=True, fresh_rc=2, fresh_msg="Traceback (most recent call last): boom")
    assert r.returncode == 1 and "freshness check failed" in r.stdout and "not a stale product" in r.stdout, r.stdout + r.stderr
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()
    assert log_lines(tmp_path)[-1]["gate"]["code"] == "freshness_check_failed"


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_a_deploy_that_answers_goes_live(tmp_path, svc):
    r, deploys, sha12 = felix_deploy(tmp_path, svc=svc, answers=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.readlink(deploys / svc) == f"sp2-{sha12}"
    assert log_lines(tmp_path)[-1]["phase"] == "live"


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_a_dirty_staged_checkout_is_refused_with_exit_7_before_the_switch(tmp_path, svc):
    """A staged checkout with a stray file would serve a -dirty commit: exit 7, nothing switched, nothing started."""
    r, deploys, _ = felix_deploy(tmp_path, svc=svc, answers=True, dirty=True)
    assert r.returncode == 7 and "is not clean" in r.stdout and "stray.txt" in r.stdout, r.stdout + r.stderr
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()


def test_real_refuses_a_sim_that_does_not_serve_an_ancestor(tmp_path):
    """real may lag sim, never lead it: the sim hub serves a commit HEAD is not an ancestor of, so real is refused before anything is staged."""
    r, deploys, _ = felix_deploy(tmp_path, svc="real", answers="ffffffffffff")
    assert r.returncode == 2 and "deploy sim first" in r.stdout, r.stdout + r.stderr
    assert not (deploys / "real").exists() and log_lines(tmp_path)[-1]["gate"]["code"] == "real_ahead_of_sim"


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_a_refused_harvest_stops_the_deploy_and_says_so(tmp_path, svc):
    """--assets-from a lane whose products the staged checkout judges stale: the harvest's own exit (4) is the deploy's, logged as harvest_refused."""
    lane = tmp_path / "lane"
    (lane / "web/assets").mkdir(parents=True)
    (lane / "web/assets/rig.json").write_text("{}")
    r, deploys, _ = felix_deploy(tmp_path, svc=svc, answers=True, fresh_rc=1, fresh_msg="motion_space.json  stale: rig.json", args=("--assets-from", str(lane)))
    assert r.returncode == 4 and "stale for" in r.stderr, r.stdout + r.stderr
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "refused" and last["gate"]["code"] == "harvest_refused"


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_build_assets_starts_the_build_in_the_background_and_switches_nothing(tmp_path, svc):
    """--build-assets: npm run assets in the staged checkout under the lane, logged as building; the deploy returns at once, before the switch."""
    r, deploys, sha12 = felix_deploy(tmp_path, svc=svc, answers=True, args=("--build-assets",))
    assert r.returncode == 0 and "npm run assets in the background" in r.stdout, r.stdout + r.stderr
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()
    assert log_lines(tmp_path)[-1]["phase"] == "building"
    assert (tmp_path / "state/logs" / f"assets-{sha12}.log").exists()


def test_deploy_runs_on_felix_only(tmp_path):
    """Run on oscar (11-30) it made ~/deploy there and built the assets on oscar's lane: it refuses any Mac but felix, saying how."""
    env = {**shims(tmp_path), "SP2_STATE_DIR": str(tmp_path / "s"), "SP2_DEPLOY_DIR": str(tmp_path / "deploy"), "SP2_DEPLOY_LOCKED": "1", "SP2_PLAT_MACHINE": "oscar"}
    r = subprocess.run(["sh", str(DEPLOY / "deploy-felix.sh"), "sim", "main"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 64 and "run on felix, this is oscar" in r.stderr and not (tmp_path / "deploy").exists()
