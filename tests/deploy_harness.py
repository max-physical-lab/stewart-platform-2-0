"""The deploy scripts' harness: PATH shims, a harvest run, and deploy-felix.sh against a throwaway checkout, bare remote and twin (no
launchd, nothing started). Shared by tests/test_deploy_scripts.py and tests/test_deploy_felix.py."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from source import jitdir

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
SWITCH_MARK = "== switch =="
REAL_UV = shutil.which("uv") or "uv"  # the shims forward the daemon check to the real uv (felix_deploy)

# put before a script that a file's mode has to stop: root passes every mode check, so as root (a container) it runs without that right
MODES_HOLD = ["setpriv", "--bounding-set", "-dac_override,-dac_read_search"] if os.geteuid() == 0 else []


def ops_sh() -> str:
    """hw-console's shell tools (hwc/ops/sh), found the way every script of this repo finds them (tools/plat.sh)."""
    return subprocess.run(
        ["sh", "-c", f'. "{ROOT}/tools/plat.sh" && printf %s "$HWC_OPS_SH"'], capture_output=True, text=True, check=True
    ).stdout


def shims(tmp: Path, **scripts: str) -> dict:
    """PATH with these commands first (each a sh script body); every call is appended to tmp/calls."""
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    for name, body in scripts.items():
        f = b / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> {tmp}/calls\n{body}\n')
        f.chmod(0o755)
        parsed = subprocess.run(
            ["sh", "-n", str(f)], capture_output=True, text=True
        )  # a stub that does not parse fails here, not as a deploy's exit code
        if parsed.returncode != 0:
            raise AssertionError(f"stub {name} does not parse: {parsed.stderr.strip()}")
    return {**os.environ, "PATH": f"{b}:{os.environ['PATH']}"}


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
    (dep / "tools").mkdir()
    (dep / "tools/assets-pull.sh").write_text(
        "exit 0\n"
    )  # (deploy/ops.json repair_cmd runs it first; the verdict is the stubbed judge's)
    uv = f"case \"$*\" in *assetsfresh*) echo '{out}' >&2; exit {rc};; esac\nexit 0"
    env = {**shims(tmp, uv=uv), "SP2_STATE_DIR": str(tmp / "s"), "SP2_DEPLOY_DIR": str(tmp / "deploy")}
    return subprocess.run(
        ["sh", str(DEPLOY / "harvest-assets.sh"), str(lane), "abcdef123456"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    ), dep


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


def _tool_stubs(repo: Path, tmp: Path, felix_copy: str) -> None:
    """The repo's tools the asset build runs: stubs. `felix_copy`: felix_deploy's."""
    (
        repo / "tools"
    ).mkdir()  # the table's build_cmd: the node link and the lane (which just runs its command); `npm` is a shim
    (repo / "tools/felix-venv.sh").write_text("exit 0\n")
    (repo / "tools/lane.sh").write_text('shift\nexec "$@"\n')
    placed = f': > "web/assets/{felix_copy}"' if felix_copy else ":"
    (repo / "tools/assets-pull.sh").write_text(
        f'echo "assets-pull $*" >> {tmp}/calls\n[ "$*" != "--repairable felix" ] || {placed}\n'
    )


def felix_deploy(
    tmp: Path,
    *,
    svc: str = "sim",
    installed: bool = True,
    live: bool = True,
    link: str | None = None,
    fresh_rc: int = 0,
    repair_rc: int = 0,
    answers: bool | str = False,
    fresh_msg: str = "stale assets (check: contacts): fixture",
    env_file: str | None = "SP2_MACHINE=emu\n",
    dirty: bool = False,
    args: tuple[str, ...] = (),
    prepare_args: tuple[str, ...] = (),
    only_prepare: bool = False,
    prepare: bool = True,
    reject_push: bool = False,
    prev_answers: bool = False,
    camd_pid: int | None = None,
    repair_msg: str = "",
    felix_copy: str = "",
    build_args: tuple[str, ...] | None = None,
    daemon: bool = True,
) -> tuple[subprocess.CompletedProcess, Path, str]:
    """deploy/deploy-felix.sh in a sandbox, the two halves in turn: `--prepare-only HEAD *prepare_args`, then (when it passes and not `only_prepare`)
    `<svc> HEAD *args`; returns the first one that fails, else the switch. A repo to deploy, ~/deploy with the twin's sp2-live (a checkout of its own) and
    an optional `<svc>` symlink, shims for uv (the read-only freshness judge, the switch's, answers fresh_rc and the repairing one, the prepare's, repair_rc; `dirty` leaves a stray file in the staged checkout), launchctl
    (`print` says installed), curl (answers the new sha, or `answers` when it is a sha string, or nothing, on the path the service's probe names:
    the sim hub's /api/deploy and the poll both; camd's /status only, so a camd poll of /api/deploy finds nothing). `camd_pid`: a REAL deploy's
    camd (restart_camd, #368): lsof names that pid as camd's listener, and camd's /status answers the new sha once it is gone. Returns (result, deploy dir, the new sha12). Nothing is loaded into launchd; the calls are in tmp/calls.
    `felix_copy`: the file the asset build's `assets-pull.sh --repairable felix` leaves in web/assets; `repairable` is the one a --repair that
    succeeds (repair_rc 0) turns fresh (#915). `build_args`: deploy/build-assets.sh alone with them, inside a jobdesk task, instead of the
    deploy; its jobdesk is a shim that runs a submitted full build when it is waited for. `daemon`: whether HEAD's rtcore daemon is in the
    cache (a stamped stand-in in a fake cache; the prepare's check, host/tools/preflight.py, judges it for real)."""
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@t")
    repo, deploys = tmp / "repo", tmp / "deploy"
    (repo / "web/assets").mkdir(parents=True)
    (repo / "web/assets/rig.json").write_text("{}")
    (
        repo / "deploy"
    ).mkdir()  # the staged checkout has the deploy files it runs: the ops table and the hooks (the environment, the launch)
    shutil.copy(
        ROOT / "uv.lock", repo / "uv.lock"
    )  # hwc ops deploy keys the release's environment by its uv.lock (venv.sh, #497): no lock, no deploy
    shutil.copy(DEPLOY / "ops.json", repo / "deploy" / "ops.json")
    shutil.copy(
        DEPLOY / "camd.command", repo / "deploy" / "camd.command"
    )  # the launcher a live deploy writes (deploy/hooks/launcher.sh, #548)
    shutil.copytree(DEPLOY / "hooks", repo / "deploy" / "hooks")
    _tool_stubs(repo, tmp, felix_copy)
    subprocess.run([*git, "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "-C", str(repo), "add", "-A"], check=True)
    subprocess.run([*git, "-C", str(repo), "commit", "-qm", "the commit to deploy"], check=True)
    subprocess.run(
        [*git, "-C", str(repo), "remote", "add", "origin", str(_bare_remote(tmp, git, reject_push))], check=True
    )
    sha12 = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    deploys.mkdir()
    if live:
        _twin_checkout(deploys / "sp2-live", git)
    if link:
        (deploys / svc).symlink_to(link)
    if (
        env_file is not None and not (tmp / f"state/env/{svc}.env").exists()
    ):  # the service's environment file (sp2-host.sh needs it)
        (tmp / "state/env").mkdir(parents=True, exist_ok=True)
        (tmp / f"state/env/{svc}.env").write_text(env_file)
    stray = (
        'echo stray > "$PWD/stray.txt"' if dirty else ":"
    )  # an untracked file in the staged checkout: git status is not clean
    uv = (
        f'case "$1" in sync) {stray}; mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"; : > "$UV_PROJECT_ENVIRONMENT/bin/python"; chmod +x "$UV_PROJECT_ENVIRONMENT/bin/python"; exit 0;; esac\n'
        f'case "$*" in *host.tools.preflight*) exec {REAL_UV} "$@";; esac\n'  # the daemon check runs for real (#1522)
        f'case "$*" in *"hwc path ops"*) echo "{ops_sh()}"; exit 0;; esac\n'  # the environment's hwc names its shell tools: the release gets a copy
        f"case \"$*\" in *assetsfresh*--repair*) [ ! -f web/assets/repairable ] || [ {repair_rc} -ne 0 ] || : > repaired.marker; echo '{repair_msg}' >&2; exit {repair_rc};; esac\n"
        'case "$*" in *assetsfresh*) [ ! -f built.marker ] || exit 0; [ ! -f repaired.marker ] || exit 0;; esac\n'  # a tree the build or a repair ran in judges fresh
        f"case \"$*\" in *assetsfresh*) echo '{fresh_msg}' >&2; exit {fresh_rc};; esac\n"
        'case "$*" in *" -c "*) exit 0;; esac\n'
        f'case "$*" in *--check*) echo "rig=$SP2_RIG machine=$SP2_MACHINE camera=$SP2_CAMERA state=$SP2_STATE_DIR" > {tmp}/check-env; echo \'{{"ok": true}}\'; exit 0;; esac\n'
        "exit 0"
    )
    lc = f'case "$1" in print) exit {0 if installed else 1};; esac\nexit 0'
    answer = sha12 if answers is True else answers or None
    probe = (
        "/status" if svc == "camd" else "/api/deploy"
    )  # the path the service answers its sha on (deploy/ops.json probe)
    # what answers follows the symlink: the new version while it points at the new checkout (or nowhere: the simsha query), else the previous
    # checkout's HEAD when prev_answers (a rollback that answers), else nothing (a previous version that does not answer)
    new_ans = f"'{answer}'" if answer else "''"
    prev_ans = f'"$(git -C "{deploys}/$cur" rev-parse --short=12 HEAD)"' if prev_answers else "''"
    camd = (
        f'case "$*" in *":8751/status"*) kill -0 {camd_pid} 2>/dev/null && exit 7; echo \'{{"sha": "{sha12}"}}\'; exit 0;; esac\n'
        if camd_pid
        else ""
    )
    curl = (
        camd + f'case "$*" in *"{probe}"*) ;; *) exit 7;; esac\n'
        f'cur=$(readlink "{deploys}/{svc}" 2>/dev/null)\n'
        f'case "$cur" in ""|"sp2-{sha12}") s={new_ans};; *) s={prev_ans};; esac\n'
        'test -n "$s" || exit 7\n'
        'echo "{\\"sha\\": \\"$s\\"}"'
    )
    env = {
        **shims(
            tmp,
            uv=uv,
            launchctl=lc,
            curl=curl,
            npm=f'touch built.marker; echo "kept-by-judge=$SP2_KEPT_BY_JUDGE" >> {tmp}/calls; echo "built-over=$(echo web/assets/*)" >> {tmp}/calls',
            # always a stand-in: a REAL deploy kills the listener lsof names, and on felix the real one names the running camd (#1071)
            lsof=f"echo {camd_pid}" if camd_pid else "exit 1",
        ),
        "HOME": str(tmp),
        # the machine's kernels, not an empty cache under that HOME: the daemon check's imports compiled them again in every test
        "SP2_NUMBA_CACHE": str(jitdir.ROOT_DIR),
        "SP2_STATE_DIR": str(tmp / "state"),
        "SP2_DEPLOY_DIR": str(deploys),
        "SP2_REPO": str(repo),
        "HWC_DEPLOY_LOCKED": "1",
        "SP2_POLL_S": "1",
        "SP2_PLAT_MACHINE": "felix",
        **_daemon_env(tmp, daemon),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    for grant in ("SP2_LANE_HELD", "SP2_WORKERS"):  # the test's own job grant is not the deploy's
        env.pop(grant, None)
    return _run_halves(tmp, env, repo, deploys, svc, sha12, prepare, only_prepare, prepare_args, args, build_args)


def _daemon_env(tmp: Path, daemon: bool) -> dict:
    """The rtcore daemon HEAD's check finds: a stamped stand-in in a fake cache for HEAD's key, or none. SP2_DAEMON_BIN names a file that
    is not there when none is wanted, so no local build of this checkout is taken for it."""
    if not daemon:
        return {"SP2_DAEMON_BIN": str(tmp / "no-daemon")}
    key = subprocess.run(
        ["sh", str(DEPLOY / "build-rtcore.sh"), "--hash"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()
    cache = tmp / "rtcache"
    cache.mkdir()
    binary = cache / f"sp2-daemon-{key}"
    binary.write_text("#!/bin/sh\nexit 0\n")
    binary.chmod(0o755)
    (cache / f"sp2-daemon-{key}.stamp").write_text(f"{key} {hashlib.sha256(binary.read_bytes()).hexdigest()}\n")
    return {"SP2_RTCORE_CACHE": str(cache)}


def _run_build(tmp, env, repo, build_args):
    """deploy/build-assets.sh inside a task, with a jobdesk that runs the submitted full build when it is waited for, as the queue would: without
    the submitter's exports."""
    script = DEPLOY / "build-assets.sh"
    jd = shims(
        tmp,
        jobdesk=f'echo "jobdesk $*" >> {tmp}/calls\ncase "$1" in asset-full) echo "$2" > {tmp}/asked; echo 7;;\n'
        f'wait) env -u SP2_KEPT_BY_JUDGE -u UV_PROJECT_ENVIRONMENT sh {script} --full "$(cat {tmp}/asked)";; esac',
    )["PATH"]
    env = env | {"SP2_JOBDESK": f"{jd.split(os.pathsep)[0]}/jobdesk", "JOBDESK_TASK": "outer"}
    return subprocess.run(
        ["sh", str(script), *build_args], env=env, capture_output=True, text=True, timeout=120, cwd=repo
    )


def _run_halves(tmp, env, repo, deploys, svc, sha12, prepare, only_prepare, prepare_args, args, build_args=None):
    """The prepare, then (when it passes and not `only_prepare`) the switch; the first that fails, else the switch. With `build_args`, the asset
    build instead."""
    if build_args is not None:
        return _run_build(tmp, env, repo, build_args), deploys, sha12

    def run(*a: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["sh", str(DEPLOY / "deploy-felix.sh"), *a], env=env, capture_output=True, text=True, timeout=120, cwd=repo
        )

    if prepare:
        prepared = run("--prepare-only", "HEAD", *prepare_args)
        if only_prepare or prepared.returncode != 0:
            return prepared, deploys, sha12
    with (tmp / "calls").open("a") as f:
        f.write(SWITCH_MARK + "\n")  # what the shims logged after this line is the switch's
    return run(svc, "HEAD", *args), deploys, sha12


def switch_calls(tmp: Path) -> list[str]:
    """The calls the switch made (after the prepare's)."""
    lines = (tmp / "calls").read_text().splitlines()
    return lines[lines.index(SWITCH_MARK) + 1 :]


def git_out(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def log_lines(tmp: Path) -> list[dict]:
    import json

    return [json.loads(ln) for ln in (tmp / "state/deploy.log").read_text().splitlines()]
