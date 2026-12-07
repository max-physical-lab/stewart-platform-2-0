"""tools/lockf.sh's Linux branch (SP2_PLAT_OS=linux, flock(1) for lockf(1); tests/flock_shim.pl stands in for util-linux's flock on a Mac):
a lock without -k is exclusive across the removal of its file (#130), the option forms lockf(1) takes parse (#131), a command's own status 75 is
not "already locked" (#131), and the lane's probe takes its lock on Linux when lockf_cmd is unset (#132)."""

import os
import subprocess
from pathlib import Path

from tests.waiting import holds_within, wait_until

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
LOCKF = TOOLS / "lockf.sh"
SHIM = ROOT / "tests" / "flock_shim.pl"


def linux_env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "flock-bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "flock").unlink(missing_ok=True)
    (bin_dir / "flock").symlink_to(SHIM)
    return {**{k: v for k, v in os.environ.items() if not k.startswith("SP2_")}, "PATH": f"{bin_dir}:{os.environ['PATH']}", "SP2_PLAT_OS": "linux"}


def lockf(env: dict[str, str], *args: str, **kw) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["sh", str(LOCKF), *args], env=env, capture_output=True, text=True, timeout=60, **kw)


def children_named(pid: int, word: str) -> bool:
    out = subprocess.run(["pgrep", "-P", str(pid), "-f", word], capture_output=True, text=True).stdout
    return bool(out.strip())


def test_a_lock_without_k_stays_exclusive_when_its_file_is_removed(tmp_path):
    """H holds `lk` without -k and removes it after its command. W queued on H's inode, and N starts once `lk` is gone: N must not run while W
    holds the lock. With the old shim W and N overlapped (log: W in, N in, W out)."""
    env = linux_env(tmp_path)
    lk, log = tmp_path / "lk", tmp_path / "log"
    h_held, h_release, w_release = tmp_path / "h-held", tmp_path / "h-release", tmp_path / "w-release"
    h = subprocess.Popen(
        ["sh", str(LOCKF), str(lk), "sh", "-c", f"echo H in >> {log}; touch {h_held}; while [ ! -e {h_release} ]; do sleep 0.05; done; echo H out >> {log}"],
        env=env,
    )
    wait_until(h_held.exists, 30, "H to take the lock")
    w = subprocess.Popen(
        ["sh", str(LOCKF), "-t", "30", str(lk), "sh", "-c", f"echo W in >> {log}; while [ ! -e {w_release} ]; do sleep 0.05; done; echo W out >> {log}"],
        env=env,
    )
    wait_until(lambda: children_named(w.pid, "flock"), 30, "W to queue on the lock")
    h_release.touch()
    h.wait(30)  # H removed lk under its lock before it exited; W may have made it again (its retry), so N does not wait for the path to go
    n = subprocess.Popen(["sh", str(LOCKF), "-t", "30", str(lk), "sh", "-c", f"echo N in >> {log}; echo N out >> {log}"], env=env)
    # W holds the lock it got on the old inode; N (new file) must not get in beside it: with an overlap N enters while W holds (the wait
    # ends early and the log shows in, in). Without one N waits, and the wait runs out. Then W is released.
    holds_within(lambda: "N in" in (log.read_text() if log.exists() else ""), 2)
    w_release.touch()
    w.wait(30)
    n.wait(30)
    events = [e for e in log.read_text().split() if e in ("in", "out")]
    assert events == ["in", "out"] * 3, log.read_text()


def test_the_option_forms_lockf_takes_parse(tmp_path):
    """-kt 0, -k -t0, -t0 and -kt0 are lockf's forms: the value is the -t seconds, not the lock file (the old shim read `0` as the file)."""
    env = linux_env(tmp_path)
    for args in (["-kt", "0"], ["-k", "-t0"], ["-t0", "-k"], ["-kt0"], ["-k", "-t", "0"]):
        r = lockf(env, *args, str(tmp_path / "f"), "sh", "-c", "echo ran")
        assert r.returncode == 0 and r.stdout == "ran\n", (args, r.stdout, r.stderr)
    assert not (tmp_path / "0").exists() and not (tmp_path / "-t0").exists()


def test_a_busy_lock_is_75_and_says_so_unless_quiet(tmp_path):
    """Held lock, -t 0: exit 75 with the message; -s keeps the message off, the status stays 75."""
    env = linux_env(tmp_path)
    lk = tmp_path / "busy"
    held = tmp_path / "held"
    holder = subprocess.Popen(["sh", str(LOCKF), "-k", str(lk), "sh", "-c", f"touch {held}; sleep 30"], env=env)
    try:
        wait_until(held.exists, 30, "the holder to take the lock")
        r = lockf(env, "-k", "-t", "0", str(lk), "true")
        assert r.returncode == 75 and "already locked" in r.stderr, (r.returncode, r.stderr)
        r = lockf(env, "-k", "-s", "-t", "0", str(lk), "true")
        assert r.returncode == 75 and r.stderr == "", (r.returncode, r.stderr)
    finally:
        holder.kill()
        holder.wait(30)


def test_a_command_that_exits_75_is_its_own_status_not_busy(tmp_path):
    """The command's status 75 comes back as 75 with no "already locked" (the lock was taken; lockf(1) is silent here)."""
    env = linux_env(tmp_path)
    r = lockf(env, "-k", str(tmp_path / "j"), "sh", "-c", "exit 75")
    assert r.returncode == 75 and r.stderr == "", (r.returncode, r.stderr)


def test_the_lane_probe_takes_the_linux_lock_when_lockf_cmd_is_unset(tmp_path):
    """tools/lane-lib.sh's lane_slot_free with no lockf_cmd on Linux: the shim, not a bare `lockf` (which read every free slot as held).
    Run from tools/ so the probe invokes the shim by its relative name, which resolves beside the sourcing script (tools/lockf.sh)."""
    env = linux_env(tmp_path)
    lock = tmp_path / "s.lock"
    script = f'. ./plat.sh; . ./lane-lib.sh; lane_slot_free "{lock}"; echo "free=$?"'
    r = subprocess.run(["sh", "-c", script], cwd=TOOLS, env=env, capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "free=0" and "not found" not in r.stderr, (r.stdout, r.stderr)
