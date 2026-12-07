"""The lane tests' sandbox (tests/test_lane_place.py, test_lane_never.py): a copy of tools/ with a stub felix-run.sh and a fake ssh,
a pushed git checkout, this Mac's lane in a temp dir. Every Box is closed by the test's teardown (lane_harness.reaped)."""

import os
import shutil
import subprocess
from pathlib import Path

from tests.deploy_harness import ops_sh
from tests.lane_harness import track
from tests.waiting import path_appears

ROOT = Path(__file__).resolve().parent.parent
FILES = ("run.sh", "felix-lib.sh", "lane-lib.sh", "lane-pin.sh", "lane.sh", "lane-mem.sh", "plat.sh", "assets-pull.sh", "lockf.sh", "lane-files")
FELIX, OSCAR = "chenliangyu@100.118.39.104", "chenliangyu@100.79.106.79"
FULL, FITS = "1.0", "100"  # this Mac's available GB: under the 2 GB floor + the job; plenty


class Box:
    """A copy of tools/ with a stub felix-run.sh and a fake ssh first in PATH, a git checkout (pushed) to run in, this Mac's lane in a temp dir."""

    def __init__(self, tmp: Path, me: str = "oscar") -> None:
        self.t = tmp
        self.holder: subprocess.Popen[bytes] | None = None
        self.more: list[subprocess.Popen[bytes]] = []  # hold_more's extra lane jobs, released and reaped with the holder
        track(self)
        (tmp / "tools").mkdir()
        (tmp / "bin").mkdir()
        for f in FILES:
            shutil.copy(ROOT / "tools" / f, tmp / "tools" / f)
        shutil.copytree(ROOT / "deploy", tmp / "deploy")  # felix-lib.sh and where.sh read the hosts from the ops table
        shutil.copytree(ops_sh(), tmp / ".hwc-ops")  # hwc's shell tools where a shipped copy has them (sp2_pack, tools/plat.sh)
        self.write(
            tmp / "tools" / "felix-run.sh",
            f"""
{{ echo "REMOTE=$SP2_REMOTE"; for a in "$@"; do echo "ARG:$a"; done; }} > {tmp}/stub-args
[ -e {tmp}/stub-nostart ] || : > "$SP2_RUN_STARTED"
[ ! -e {tmp}/stub-heal ] || echo {FITS} > {tmp}/avail
exit $(cat {tmp}/stub-rc 2>/dev/null || echo 0)
""",
        )
        self.write(
            tmp / "bin" / "ssh",
            f"""
echo "$*" >> {tmp}/ssh-calls
cat > {tmp}/ssh-stdin.tar
[ ! -e {tmp}/ssh-down ] || exit 255
case "$*" in *--room*) cat {tmp}/remote-room ;; *"tar -cf"*) cat {tmp}/remote-assets.tar 2>/dev/null || exit 3 ;; esac  # 3: the peer has no built assets (tools/assets-pull.sh's remote check)
""",
        )
        # the judge of a built-assets directory (both steps of tools/assets-pull.sh): stale when its motion_space JSON reads STALE
        self.write(tmp / "judge.sh", 'grep -qx STALE "$1/motion_space.json" && { echo "judge: $1 is stale (test marker)" >&2; exit 1; }; exit 0' + "\n")
        self.set_avail(FITS)
        self.set_remote(1, 0)  # the other Mac has room unless a test says otherwise
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {
            "PATH": f"{tmp}/bin:{os.environ['PATH']}",
            "SP2_PLAT_MACHINE": me,
            "SP2_LANE_MAIN": "1",
            "SP2_LANE_DIR": str(tmp / "lane"),
            "SP2_LANE_SLOTS": "8",
            "SP2_PLAT_AVAIL_FILE": str(tmp / "avail"),
            "SP2_ASSETS_JUDGE": f"sh {tmp}/judge.sh",
            "SP2_PLAT_SWAPPING": "0",
            "SP2_PLAT_SWAPUSED_MB": "0",
            "SP2_PLAT_RSS_FILE": str(tmp / "rss"),
            "SP2_LANE_RAMP_S": "0",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }
        self.repo = tmp / "repo"
        for cmd in (["init", "-q", "--bare", "origin.git"], ["clone", "-q", "origin.git", "repo"]):
            subprocess.run(["git", *cmd], cwd=tmp, env=self.env, check=True, capture_output=True)
        (self.repo / "a.txt").write_text("a\n")
        (self.repo / ".gitignore").write_text("web/\ndesign/\n")  # built products, as in the real checkout: never a dirty tree
        self.git("add", "a.txt", ".gitignore")
        self.git("commit", "-q", "-m", "a")
        self.git("push", "-q", "origin", "HEAD:main")
        (self.repo / "web" / "assets").mkdir(parents=True)  # this Mac's built assets: fresh unless a test marks them STALE
        (self.repo / "web" / "assets" / "rig.json").write_text("{}\n")
        (self.repo / "web" / "assets" / "motion_space.json").write_text("{}\n")

    def close(self) -> None:
        """Release the holder (its job ends), wait for it, and kill it if it does not: the sweep in lane_harness.reaped reaps the rest."""
        if self.holder is not None or self.more:
            (self.t / "release").touch()
            for p in ([self.holder] if self.holder is not None else []) + self.more:
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()

    @staticmethod
    def write(path: Path, body: str) -> None:
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    def git(self, *a: str) -> None:
        subprocess.run(["git", *a], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def set_avail(self, gb: str) -> None:
        (self.t / "avail").write_text(gb + "\n")

    def full(self, avail: str = FULL) -> None:
        """This Mac is full the way it is in life: a lane job holds 3 GB (its RSS, as given) and what is available is under the floor + the job. The
        request could fit when that job ends (fit 0, short): without it, a request that can never fit is "never" (fit 2), which is not full."""
        if self.holder is None:
            self.set_avail(FITS)
            hold = f"touch {self.t}/held; while [ ! -e {self.t}/release ]; do sleep 0.05; done"
            self.holder = subprocess.Popen(
                ["sh", str(self.t / "tools" / "lane.sh"), "-m", "0.5", "6", "sh", "-c", hold],
                env=self.env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            path_appears(self.t / "held", 20)
            (pid,) = (f.name for f in (self.t / "lane" / "jobs").iterdir())
            (self.t / "rss").write_text(f"{pid} {3 * 1048576}\n")
        self.set_avail(avail)

    def hold_lane(self, cwd: Path) -> None:
        """A lane job of this Mac running with working directory `cwd`, until close(): full()'s holder, placed where a test needs its cwd."""
        assert self.holder is None, "one holder per Box"
        hold = f"touch {self.t}/held; while [ ! -e {self.t}/release ]; do sleep 0.05; done"
        self.holder = subprocess.Popen(
            ["sh", str(self.t / "tools" / "lane.sh"), "-m", "0.5", "1", "sh", "-c", hold],
            env=self.env,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        path_appears(self.t / "held", 20)

    def hold_more(self, cwd: Path) -> None:
        """Another lane job of this Mac in `cwd` (two jobs at once in one checkout), until close(): waits for its marker, so it is registered."""
        marker = self.t / f"held-{len(self.more) + 2}"
        hold = f"touch {marker}; while [ ! -e {self.t}/release ]; do sleep 0.05; done"
        self.more.append(
            subprocess.Popen(
                ["sh", str(self.t / "tools" / "lane.sh"), "-m", "0.5", "1", "sh", "-c", hold],
                env=self.env,
                cwd=cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
        path_appears(marker, 20)

    def set_remote(self, fit: int, score: float) -> None:
        (self.t / "remote-room").write_text(f"room {fit} {0.0 if fit else score} 2 0.5 2 8 {0 if fit else 1} 0 0.00 3.0 0\n")

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["sh", str(self.t / "tools" / "run.sh"), *args], cwd=self.repo, env=self.env | extra, capture_output=True, text=True, timeout=60)

    def ssh_calls(self) -> list[str]:
        p = self.t / "ssh-calls"
        return p.read_text().splitlines() if p.exists() else []

    def stub_args(self) -> list[str]:
        p = self.t / "stub-args"
        return p.read_text().splitlines() if p.exists() else []


def mark_stale(b: Box) -> None:
    """This Mac's built assets are stale for the test judge (its motion_space JSON reads STALE)."""
    (b.repo / "web" / "assets" / "motion_space.json").write_text("STALE\n")


def is_stale(b: Box) -> bool:
    return (b.repo / "web" / "assets" / "motion_space.json").read_text() == "STALE\n"


def remote_copy(b: Box, stale: bool = False) -> None:
    """Felix's main checkout as tools/assets-pull.sh reads it over ssh: a tar of web/assets and cad/out (what the Box's ssh stub returns for
    `tar -cf`). `stale`: its motion_space JSON reads STALE, which the test judge refuses at the leaf step."""
    src = b.t / "peer"
    (src / "web" / "assets").mkdir(parents=True, exist_ok=True)
    (src / "web" / "assets" / "rig.json").write_text("peer\n")
    (src / "web" / "assets" / "motion_space.json").write_text("STALE\n" if stale else "peer-space\n")
    (src / "cad" / "out").mkdir(parents=True, exist_ok=True)
    (src / "cad" / "out" / "moving_plate.step").write_text("step\n")
    subprocess.run(["tar", "-C", str(src), "-cf", str(b.t / "remote-assets.tar"), "web/assets", "cad/out"], check=True)
