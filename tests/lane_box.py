"""The lane tests' sandbox (tests/test_lane_place.py, test_assets_pull*.py): a copy of tools/ with a stub felix-run.sh and a fake ssh,
a pushed git checkout, this Mac's jobdesk faked (tests/fake_jobdesk.sh: its answers are files here: `place` is a name)."""

import os
import shutil
import subprocess
from pathlib import Path

from tests.deploy_harness import MODES_HOLD, ops_sh
from tests.lane_harness import FAKE_JOBDESK

ROOT = Path(__file__).resolve().parent.parent
FILES = ("run.sh", "felix-lib.sh", "lane-lib.sh", "lane-pin.sh", "lane.sh", "plat.sh", "assets-pull.sh", "lockf.sh")
FELIX, OSCAR = "chenliangyu@100.118.39.104", "chenliangyu@100.79.106.79"


class Box:
    """A copy of tools/ with a stub felix-run.sh and a fake ssh first in PATH, a git checkout (pushed) to run in."""

    def __init__(self, tmp: Path, me: str = "oscar") -> None:
        self.t = tmp
        (tmp / "tools").mkdir()
        (tmp / "bin").mkdir()
        for f in FILES:
            shutil.copy(ROOT / "tools" / f, tmp / "tools" / f)
        shutil.copytree(ROOT / "deploy", tmp / "deploy")  # felix-lib.sh reads the hosts from the ops table
        shutil.copytree(ops_sh(), tmp / ".hwc-ops")  # hwc's shell tools, where tools/plat.sh finds them
        self.write(
            tmp / "tools" / "felix-run.sh",
            f"""
{{ echo "REMOTE=$SP2_REMOTE"; for a in "$@"; do echo "ARG:$a"; done; }} > {tmp}/stub-args
[ -e {tmp}/stub-nostart ] || : > "$SP2_RUN_STARTED"
exit $(cat {tmp}/stub-rc 2>/dev/null || echo 0)
""",
        )
        self.write(
            tmp / "bin" / "ssh",
            f"""
echo "$*" >> {tmp}/ssh-calls
cat > /dev/null
[ ! -e {tmp}/ssh-down ] || exit 255
case "$*" in *"tar -c"*) cat {tmp}/remote-assets.tar 2>/dev/null || exit 3 ;; esac  # 3: the peer has no built assets (tools/assets-pull.sh's remote check)
""",
        )
        # the judge of a built-assets directory (both steps of tools/assets-pull.sh): stale when its motion_space JSON reads STALE
        self.write(
            tmp / "judge.sh",
            'grep -qx STALE "$1/motion_space.json" && { echo "judge: $1 is stale (test marker)" >&2; exit 1; }; exit 0'
            + "\n",
        )
        self.set_place(
            "felix" if me == "oscar" else "here"
        )  # jobdesk says felix from oscar (felix first), here on felix, unless a test says otherwise
        (tmp / "home").mkdir(exist_ok=True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {
            "PATH": f"{tmp}/bin:{os.environ['PATH']}",
            "HOME": str(
                tmp / "home"
            ),  # the product search reads $HOME's cache and deploys: a Mac's real ones reached the test (#888)
            "SP2_PLAT_MACHINE": me,
            "SP2_LANE_MAIN": "1",
            "SP2_JOBDESK": str(FAKE_JOBDESK),
            "FAKE_JOBDESK": str(tmp),
            "SP2_ASSETS_JUDGE": f"sh {tmp}/judge.sh",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }
        self.repo = tmp / "repo"
        for cmd in (["init", "-q", "--bare", "origin.git"], ["clone", "-q", "origin.git", "repo"]):
            subprocess.run(["git", *cmd], cwd=tmp, env=self.env, check=True, capture_output=True)
        (self.repo / "a.txt").write_text("a\n")
        (self.repo / ".gitignore").write_text(
            "web/\ndesign/\n"
        )  # built products, as in the real checkout: never a dirty tree
        self.git("add", "a.txt", ".gitignore")
        self.git("commit", "-q", "-m", "a")
        self.git("push", "-q", "origin", "HEAD:main")
        (self.repo / "web" / "assets").mkdir(
            parents=True
        )  # this Mac's built assets: fresh unless a test marks them STALE
        (self.repo / "web" / "assets" / "rig.json").write_text("{}\n")
        (self.repo / "web" / "assets" / "motion_space.json").write_text("{}\n")

    @staticmethod
    def write(path: Path, body: str) -> None:
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    def git(self, *a: str) -> None:
        subprocess.run(["git", *a], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def set_place(self, where: str) -> None:
        """What this Mac's `jobdesk place` answers: a machine of its table, or here."""
        (self.t / "place").write_text(f"{where}\n")

    def hold_lane(self, cwd: Path) -> None:
        """A job of this Mac's queue runs in `cwd`: jobdesk answers "busy" for that checkout."""
        with (self.t / "busy").open("a") as f:
            f.write(f"{cwd}\n")

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*MODES_HOLD, "sh", str(self.t / "tools" / "run.sh"), *args],
            cwd=self.repo,
            env=self.env | extra,
            capture_output=True,
            text=True,
            timeout=60,
        )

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
    `tar -czf`). `stale`: its motion_space JSON reads STALE, which the test judge refuses at the leaf step."""
    src = b.t / "peer"
    (src / "web" / "assets").mkdir(parents=True, exist_ok=True)
    (src / "web" / "assets" / "rig.json").write_text("peer\n")
    (src / "web" / "assets" / "motion_space.json").write_text("STALE\n" if stale else "peer-space\n")
    (src / "cad" / "out").mkdir(parents=True, exist_ok=True)
    (src / "cad" / "out" / "moving_plate.step").write_text("step\n")
    subprocess.run(["tar", "-C", str(src), "-cf", str(b.t / "remote-assets.tar"), "web/assets", "cad/out"], check=True)
