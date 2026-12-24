"""tools/felix-run.sh detached jobs (2026-12-02): a job on felix outlives its client. The "felix" here is this Mac under a fake HOME: a fake
ssh runs each remote command locally (the last argument, under HOME), the run worktree is a clone of this checkout, the venv is a stub.
What it proves: a client killed mid-job (SIGKILL of its process group) leaves the job running to its rc; `--attach` then prints the rest of
the output exactly once and exits with the job's rc; SIGTERM to the client kills the job's group and its rc says so; a live job is
never swept by felix-gc."""

import atexit
import functools
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from tests.lane_harness import env as lane_env, lockf_shim, reaped  # noqa: F401 — autouse: lanes torn down at the end

ROOT = Path(__file__).resolve().parent.parent
FELIX_RUN = ROOT / "tools" / "felix-run.sh"
FELIX_GC = ROOT / "tools" / "felix-gc.sh"
SSH_STUB = """#!/bin/sh
# fake ssh: the last argument is the remote command; it runs here, under this HOME (the test's fake felix)
for last; do :; done
[ ! -e "$FAKE_SSH_DOWN" ] || exit 255
# link-node: the run's own command runs in its worktree (where it links is what is tested), the keyed directory being FAKE_NODE; the verb's own
# work (the key, the build, a real directory kept) is tests/test_felix_venv.py's
case $last in *link-node*) last=$(printf '%s' "$last" | sed "s|sh tools/felix-venv.sh link-node [^|)]*|ln -sfn $FAKE_NODE/node_modules node_modules|")
  case $last in *link-node*) echo "fake ssh: felix-run's link-node call changed shape; update SSH_STUB" >&2; exit 97 ;; esac  # (never a real npm ci)
  cd "$HOME" || exit 1; exec sh -c "$last" ;; esac
# the keyed venv: lane.sh refuses (78) a project python that cannot import hwc.ops (#455), so the stub's bin/python is this test's own interpreter
case $last in *felix-venv.sh*) mkdir -p "$FAKE_VENV/bin"; printf '#!/bin/sh\nexec "%s" "$@"\n' "$FAKE_PY" > "$FAKE_VENV/bin/python"; chmod +x "$FAKE_VENV/bin/python"; echo "$FAKE_VENV"; exit 0 ;; esac
# FAKE_SSH_DROP_START set: the start runs on felix and its reply is lost (the connection drops after the remote side acted)
case $last in *"-- 'start'"*) if [ -e "$FAKE_SSH_DROP_START" ]; then sh -c "$last" >/dev/null 2>&1; exit 255; fi ;; esac
cd "$HOME" || exit 1  # a remote shell starts in the home directory
exec sh -c "$last"
"""
TICKS = "i=1; while [ $i -le {n} ]; do echo tick $i; sleep 0.2; i=$((i+1)); done"


@functools.cache
def _template_repo() -> Path:
    """One-commit synthetic git repo carrying `tools/`, `core/`, and a `plant/visual.py` marker (built once per pytest process so Sandbox does not clone 5k commits + STEP files per test)."""
    tmpl = Path(tempfile.mkdtemp(prefix="sp2-felix-tmpl-"))
    atexit.register(shutil.rmtree, str(tmpl), True)
    for sub in ("tools", "core"):
        shutil.copytree(ROOT / sub, tmpl / sub, ignore=shutil.ignore_patterns("__pycache__"))
    (tmpl / "plant").mkdir()
    (tmpl / "plant" / "visual.py").write_text("")  # lets tools/lane.sh size lanes identically to the real checkout

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(tmpl), *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )

    git("init", "-q", "-b", "main")
    git("config", "user.name", "sp2-test")
    git("config", "user.email", "sp2-test@local")
    git("add", "tools", "core", "plant/visual.py")
    git("commit", "-q", "--no-gpg-sign", "--no-verify", "-m", "init")
    return tmpl


class Sandbox:
    def __init__(self, tmp: Path) -> None:
        self.home = tmp / "home"
        self.repo = self.home / "project" / "max-physical-lab" / "stewart-platform-2-0"
        self.client = tmp / "client"
        self.bin = tmp / "bin"
        self.repo.parent.mkdir(parents=True)
        self.bin.mkdir()
        (tmp / "tmp").mkdir()
        self.run_marker = str(tmp / "tmp" / "sp2-run-")
        tmpl = str(_template_repo())
        for dest in (self.repo, self.client):
            # --no-hardlinks: the template and tmp_path may sit on different filesystems (a CI container's bind mount); --local would hardlink
            # the objects and fail with EXDEV there. The job path itself makes worktrees, never this clone.
            subprocess.run(["git", "clone", "-q", "--local", "--no-hardlinks", tmpl, str(dest)], check=True)
        (self.bin / "ssh").write_text(SSH_STUB)
        (self.bin / "ssh").chmod(0o755)
        lockf_shim(self.bin)  # the fake felix's lockf(1) (felix-lib.sh takes the job's lock with it)
        self.env = lane_env(
            tmp,
            SP2_FELIX_HEARTBEAT_S="100000",
            SP2_ATTACH_GIVEUP_S="20",
            TMPDIR=str(tmp / "tmp"),
            SP2_RUN_MARKER=str(
                tmp / "tmp" / "sp2-run-"
            ),  # (its own run worktrees: a parallel sandbox's sweep never reaches them, #602)
            HOME=str(self.home),
            PATH=f"{self.bin}:{tmp / 'empty bin'}:{os.environ['PATH']}",
            FAKE_VENV=str(tmp / "venv"),
            FAKE_PY=sys.executable,
            FAKE_NODE=str(tmp / "node"),
            FAKE_SSH_DOWN=str(tmp / "ssh-down"),
            FAKE_SSH_DROP_START=str(tmp / "drop-start"),
        )

    def records(self) -> list[Path]:
        return sorted((self.home / "sp2-state" / "jobs").glob("*"))

    def mirror(self) -> Path | None:
        found = sorted((self.client / ".git" / "sp2-runs").glob("*.log"))
        return found[0] if found else None


class Out:
    """The client's stdout, read on a thread: the bytes it showed so far."""

    def __init__(self, p: subprocess.Popen) -> None:
        self.buf = bytearray()
        self.eof = False
        assert p.stdout is not None
        threading.Thread(target=self._pump, args=(p.stdout.fileno(),), daemon=True).start()

    def _pump(self, fd: int) -> None:
        while chunk := os.read(fd, 4096):
            self.buf += chunk
        self.eof = True


def until(pred, t: float = 60.0) -> None:
    end = time.time() + t
    while not pred():
        assert time.time() < end, "timed out"
        time.sleep(0.1)


def start_client(s: Sandbox, cmd: str) -> tuple[subprocess.Popen, Out]:
    p = subprocess.Popen(
        ["sh", str(FELIX_RUN), "-m", "0.5", "1", "HEAD", cmd],
        cwd=s.client,
        env=s.env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    return p, Out(p)


def mirror_has(s: Sandbox, text: bytes) -> bool:
    m = s.mirror()
    return m is not None and text in m.read_bytes()


def meta_run(rec: Path) -> Path:
    line = next(x for x in (rec / "meta.json").read_text().splitlines() if x.startswith(' "run":'))
    return Path(line.split('"')[3])


def test_the_clients_origin_main_goes_with_the_run_and_is_never_wound_back(tmp_path):
    """#700: the lint's BASE and a rule test read origin/main on the machine the run lands on. The fake felix cannot fetch its own here (a
    node has no remote at all), so only what the client sends moves it."""
    s = Sandbox(tmp_path)

    def git(where: Path, *args: str) -> str:
        me = ["-c", "user.name=sp2-test", "-c", "user.email=sp2-test@local"]
        return subprocess.run(
            ["git", "-C", str(where), *me, *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    git(s.repo, "remote", "set-url", "origin", str(tmp_path / "nowhere"))
    older = git(s.client, "rev-parse", "HEAD")
    later = git(s.client, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "later")
    for mine in (later, older):  # a newer one is brought; an older one does not take it back
        git(s.client, "update-ref", "refs/remotes/origin/main", mine)
        r = subprocess.run(
            ["sh", str(FELIX_RUN), "-m", "0.5", "1", "HEAD", "git rev-parse origin/main"],
            cwd=s.client,
            env=s.env,
            capture_output=True,
            text=True,
            timeout=240,
        )
        said = [x for x in r.stderr.splitlines() if "origin/main" in x]
        assert r.returncode == 0 and later in r.stdout, (r.stdout, said)
    assert any("origin/main not moved" in x and "rejected" in x for x in said), said


def test_a_node_is_sent_only_the_commits_it_does_not_hold(tmp_path):
    """A ship sends one commit to a node as often as it has tasks: the first run pushes it and origin/main, the next ones neither (each push
    is ~5 s to a far node), and what moved in between is pushed again."""
    s = Sandbox(tmp_path)
    jobdesk = s.home / ".local" / "bin" / "jobdesk"  # the host table's one question: `jobdesk node ssh <name>`
    jobdesk.parent.mkdir(parents=True)
    jobdesk.write_text("#!/bin/sh\necho node1.invalid\n")
    jobdesk.chmod(0o755)
    calls = tmp_path / "ssh-calls"
    (s.bin / "ssh").rename(s.bin / "ssh-run")
    (s.bin / "ssh").write_text(
        f'#!/bin/sh\nfor last; do :; done\necho "$last" >>"{calls}"\nexec "{s.bin}/ssh-run" "$@"\n'
    )
    (s.bin / "ssh").chmod(0o755)

    def git(*args: str) -> str:
        me = ["-c", "user.name=sp2-test", "-c", "user.email=sp2-test@local"]
        return subprocess.run(
            ["git", "-C", str(s.client), *me, *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(name: str) -> str:
        return git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", name)

    def pushes(ref: str) -> int:
        """The git pushes of one run of `ref`, which must have run that commit beside this checkout's origin/main."""
        calls.write_text("")
        r = subprocess.run(
            ["sh", str(FELIX_RUN), "-m", "0.5", "1", ref, "git rev-parse HEAD origin/main"],
            cwd=s.client,
            env=s.env | {"SP2_REMOTE": "node1"},
            capture_output=True,
            text=True,
            timeout=240,
        )
        assert r.returncode == 0, r.stderr
        assert r.stdout.split()[:2] == [ref, git("rev-parse", "refs/remotes/origin/main")], r.stdout
        return calls.read_text().count("git-receive-pack")

    ref = commit("the branch")
    git("update-ref", "refs/remotes/origin/main", commit("main"))
    assert [pushes(ref), pushes(ref)] == [2, 0]
    assert pushes(commit("a fix on the branch")) == 1
    git(
        "update-ref",
        "refs/remotes/origin/main",
        git("commit-tree", "HEAD^{tree}", "-p", "origin/main", "-m", "main moved"),
    )
    assert [pushes(ref), pushes(ref)] == [1, 0]


def test_the_job_outlives_its_client_and_attach_returns_the_rest_once(tmp_path):
    s = Sandbox(tmp_path)
    p, out = start_client(s, TICKS.format(n=30))
    # the client has shown what the mirror holds (the kill then leaves the two views the same bytes)
    until(lambda: mirror_has(s, b"tick 5\n") and len(out.buf) == (s.mirror() or Path()).stat().st_size)
    os.killpg(p.pid, signal.SIGKILL)  # the laptop goes away: the client and its ssh children, nothing else
    p.wait()
    (rec,) = s.records()
    until(lambda: (rec / "rc").exists(), 60)
    assert (rec / "rc").read_text().strip() == "0"
    log = (rec / "log").read_bytes()
    assert log.count(b"tick 30\n") == 1
    gc = subprocess.run(["sh", str(FELIX_GC), "-n"], cwd=s.client, env=s.env, capture_output=True, text=True)
    assert "busy (job running or outputs not collected)" in gc.stdout, (
        gc.stdout + gc.stderr
    )  # finished, not collected: kept
    jobs = subprocess.run(["sh", str(FELIX_RUN), "--jobs"], cwd=s.client, env=s.env, capture_output=True, text=True)
    assert f"{rec.name}  done 0  " in jobs.stdout, jobs.stdout
    a = subprocess.run(["sh", str(FELIX_RUN), "--attach", rec.name], cwd=s.client, env=s.env, capture_output=True)
    assert a.returncode == 0, a.stderr
    summary = a.stdout.rstrip(b"\n").rsplit(b"\n", 1)[-1]
    assert summary.endswith(b"exit 0"), summary
    body = a.stdout[: len(a.stdout) - len(summary) - 1]
    assert bytes(out.buf) + body == log  # the client's view and the attach's view, joined: the whole log, once
    assert (rec / "collected").exists() and not meta_run(rec).exists()


def test_sigterm_to_the_client_kills_the_job_group_and_its_worktree(tmp_path):
    s = Sandbox(tmp_path)
    p, _out = start_client(s, TICKS.format(n=30))
    until(lambda: mirror_has(s, b"tick 3\n"))
    p.send_signal(signal.SIGTERM)
    assert p.wait(60) == 143, p.stderr.read() if p.stderr else ""
    (rec,) = s.records()
    assert (rec / "rc").read_text().strip() == "143"
    assert (rec / "collected").exists()
    assert not meta_run(rec).exists()
    size = (rec / "log").stat().st_size
    time.sleep(1.0)
    assert (rec / "log").stat().st_size == size  # nothing of the job still runs


def test_the_record_is_valid_json_for_a_command_with_quotes_and_backslashes(tmp_path):
    s = Sandbox(tmp_path)
    cmd = "echo 'q\"\\b'; echo ok"  # a double quote and a backslash in the command: the record must still parse
    subprocess.run(["sh", str(FELIX_RUN), "1", "HEAD", cmd], cwd=s.client, env=s.env, capture_output=True, check=True)
    (rec,) = s.records()
    meta = json.loads((rec / "meta.json").read_text())
    assert meta["cmd"] == cmd


def test_a_fast_writer_is_followed_without_repeats(tmp_path):
    """follow prints exactly the bytes it measured: a job writing while the pass runs must not repeat a chunk (2026-12-02 real run)."""
    s = Sandbox(tmp_path)
    n = 20000
    p, out = start_client(s, f"i=1; while [ $i -le {n} ]; do echo tick $i; i=$((i+1)); done")
    assert p.wait(120) == 0
    until(lambda: out.eof)
    ticks = [x for x in bytes(out.buf).splitlines() if x.startswith(b"tick ")]
    assert ticks == [f"tick {i}".encode() for i in range(1, n + 1)]


def test_a_follow_pass_starts_only_wc_and_sleep(tmp_path):
    """stewart#1109: each follower of a running job (one per shipped job, a pass a second) started 8 processes a pass (the group id read
    through rec, cat and tr every pass; the size through wc and tr), 3-4 followers the largest source of new processes on felix. The group id
    is read once; a pass runs wc and sleep only."""
    home, calls, shims = tmp_path / "home", tmp_path / "calls", tmp_path / "shims"
    shims.mkdir()
    for name in ("cat", "tr", "wc", "sleep"):
        (shims / name).write_text(f'#!/bin/sh\necho {name} >> "{calls}"\nexec {shutil.which(name)} "$@"\n')
        (shims / name).chmod(0o755)
    env = {**os.environ, "HOME": str(home)}
    job = ["sh", str(ROOT / "tools" / "felix-job.sh")]
    subprocess.run(
        [*job, "start", "fo-1", "/nonexistent", "deadbeef", "deadbee", "1", "", "sleep 4", "sleep 4", "", ""],
        check=True,
        env=env,
        capture_output=True,
    )
    followed = subprocess.run(
        [*job, "follow", "fo-1", "0"], env=env | {"PATH": f"{shims}:{env['PATH']}"}, capture_output=True, timeout=30
    )
    assert followed.returncode == 0
    said = calls.read_text().split()
    passes = said.count("sleep")
    assert passes >= 2, said  # (the job lasted passes enough to tell one read from one a pass)
    assert said.count("cat") + said.count("tr") <= 2 and said.count("wc") <= passes + 1, said


def test_a_multi_line_command_is_recorded_exactly_so_a_rerun_replays_it(tmp_path):
    """jesc used to turn a newline into a space, so --rerun (which replays the cmd field of the job's meta record) ran a different command. The record must decode to the
    original bytes: newlines and tabs escaped, and the job's own text unchanged."""
    home = tmp_path / "home"
    cmd = 'cd x\nmake\tall "quoted" back\\slash'
    env = {**os.environ, "HOME": str(home)}
    subprocess.run(
        [
            "sh",
            str(ROOT / "tools" / "felix-job.sh"),
            "start",
            "rr-1",
            "/nonexistent",
            "deadbeef",
            "deadbee",
            "1",
            "",
            cmd,
            "true",
            "",
            "",
        ],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )
    meta = subprocess.run(
        ["sh", str(ROOT / "tools" / "felix-job.sh"), "meta", "rr-1"],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    ).stdout
    assert json.loads(meta)["cmd"] == cmd


def test_a_run_links_the_node_modules_keyed_by_its_package_lock_not_felix_mains(tmp_path):
    """#367: the run's worktree links the node_modules felix-venv.sh link-node gives for its package-lock.json, not ~/<repo>/node_modules."""
    s = Sandbox(tmp_path)
    (tmp_path / "node" / "node_modules").mkdir(parents=True)
    r = subprocess.run(
        ["sh", str(FELIX_RUN), "1", "HEAD", "echo link=$(readlink node_modules)"],
        cwd=s.client,
        env=s.env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stderr
    assert f"link={tmp_path / 'node' / 'node_modules'}" in r.stdout


def test_shipped_assets_send_only_what_differs_from_felix_mains_into_a_copy_of_the_runs_own(tmp_path):
    """#571: a run whose assets differ from felix main's in a record sent all of them (138 MB) for every job."""
    s = Sandbox(tmp_path)
    (s.bin / "uv").write_text("#!/bin/sh\nexit 1\n")  # no asset signature on either side: the run ships
    (s.bin / "uv").chmod(0o755)
    for top, record in ((s.repo, "main"), (s.client, "here")):
        for name, text in (
            ("web/assets/same.bin", "same"),
            ("web/assets/delivery.json", record),
            ("cad/out/part.step", "step"),
        ):
            (top / name).parent.mkdir(parents=True, exist_ok=True)
            (top / name).write_text(text + "\n")
    (s.repo / "web" / "assets" / "only-main.json").write_text("x\n")
    (s.client / "web" / "assets" / "only here.json").write_text("new\n")
    cmd = "find web/assets cad/out -type f | LC_ALL=C sort; cat web/assets/delivery.json 'web/assets/only here.json'; echo job > web/assets/same.bin"
    r = subprocess.run(
        ["sh", str(FELIX_RUN), "-m", "0.5", "1", "HEAD", cmd],
        cwd=s.client,
        env=s.env | {"SP2_FELIX_ASSETS": "ship"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    assert "shipped 2 file(s) that differ" in r.stderr, r.stderr
    assert (
        "cad/out/part.step\nweb/assets/delivery.json\nweb/assets/only here.json\nweb/assets/same.bin\nhere\nnew\n"
        in r.stdout
    ), r.stdout
    assert (
        s.repo / "web" / "assets" / "same.bin"
    ).read_text() == "same\n"  # the job wrote its own copy, not felix main's


def gone(pidfile: Path) -> bool:
    pid = int(pidfile.read_text())
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@pytest.mark.parametrize("form", ["this Mac", "the other Mac"])
def test_a_cut_git_transfer_takes_everything_it_started(tmp_path, form):
    """#740, #768: a live link whose far end never answers; git's ssh outlives a killed git and holds the channel open."""
    cut = re.search(r"^CUT='(.*?)'$", FELIX_RUN.read_text(), re.M | re.S)
    within = re.search(r"^within\(\) .*$", FELIX_RUN.read_text(), re.M)
    assert cut and within
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    def run(seconds: int, command: str) -> subprocess.CompletedProcess[str]:
        if form == "this Mac":
            script = f"CUT={shlex.quote(cut[1])}\npush_cap={seconds}\n{within[0]}\nout=$(within {command} 2>&1)"
        else:  # felix-run sends it as text: `ssh_ <mac> "... $capped git fetch ..."`
            script = f"out=$(perl -e {shlex.quote(cut[1])} {seconds} {command} 2>&1)"
        env = os.environ | {
            "GIT_SSH_COMMAND": f"echo $$ > {tmp_path}/ssh.pid; exec sleep 30; :",
            "GIT_SSH_VARIANT": "ssh",
        }
        return subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True, timeout=20)

    assert run(1, f"git -C {tmp_path} fetch -q ssh://h/x main").returncode == 124 and gone(tmp_path / "ssh.pid")
    r = run(
        10, f"sh -c 'sleep 30 & echo $! > {tmp_path}/left.pid; exit 3'"
    )  # the parent ends first: what it left goes with it
    assert r.returncode == 3 and gone(tmp_path / "left.pid")


def test_a_send_says_where_its_time_went_in_one_line_of_named_steps(tmp_path):
    """The `send steps (s):` line (jobdesk keeps it in its ledger): once per launched job, every step named in order with its seconds."""
    s = Sandbox(tmp_path)
    (tmp_path / "node" / "node_modules").mkdir(parents=True)
    r = subprocess.run(
        ["sh", str(FELIX_RUN), "1", "HEAD", "true"],
        cwd=s.client,
        env=s.env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stderr
    lines = [x for x in r.stderr.splitlines() if x.startswith("felix-run: send steps (s):")]
    assert len(lines) == 1, r.stderr
    names = [kv.split("=")[0] for kv in lines[0].split(":", 2)[2].split()]
    assert names == ["hold", "ask", "main", "push", "worktree", "main_push", "products", "venv", "node", "start"], (
        lines[0]
    )
    assert all(re.fullmatch(r"\d+\.\d", kv.split("=")[1]) for kv in lines[0].split(":", 2)[2].split()), lines[0]


def test_start_waits_for_the_detached_group_before_follow_can_observe_it(tmp_path):
    """#1247: a cold Perl can take longer than the client's next status or follow."""
    perl = tmp_path / "perl"
    perl.write_text(f'#!/bin/sh\nif [ "$1" = -MPOSIX ]; then sleep 0.5; fi\nexec "{shutil.which("perl")}" "$@"\n')
    perl.chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    job = ["sh", str(ROOT / "tools" / "felix-job.sh")]

    def call(*args):
        return subprocess.check_output([*job, *args], env=env, text=True, timeout=15).strip()

    cmd = 'while [ ! -f "$HOME/release" ]; do sleep 0.1; done; echo done'
    started = call("start", "cold", "/nonexistent", "deadbeef", "deadbee", "1", "", "test", cmd, "", "")
    try:
        assert started.startswith("started cold pgid ")
        assert call("status", "cold").startswith("running ")
    finally:
        (tmp_path / "release").touch()
    assert call("follow", "cold", "0") == "done"
    assert call("status", "cold").startswith("done 0 ")
