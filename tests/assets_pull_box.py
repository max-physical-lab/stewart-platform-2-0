"""The assets-pull tests' shared helpers: the pull's call and its staging dirs, a lock holder, and felix's checkout as the fake ssh runs
its transfer. Used by tests/test_assets_pull.py and tests/test_assets_pull_lock.py."""

import subprocess
from pathlib import Path

from tests.deploy_harness import MODES_HOLD
from tests.lane_box import Box
from tests.waiting import path_appears


def pull(b: Box, *args: str, source: str = "felix", **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*MODES_HOLD, "sh", str(b.t / "tools" / "assets-pull.sh"), *args, source],
        cwd=b.repo,
        env=b.env | env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def staged(b: Box) -> list[Path]:
    """The staging dirs left under design/out (the lock file is there too, and is not one)."""
    return (
        sorted(p for p in (b.repo / "design" / "out").glob(".assets-pull.*") if p.is_dir())
        if (b.repo / "design" / "out").exists()
        else []
    )


def peer_checkout(b: Box) -> Path:
    """Felix's checkout, with the fake ssh running the transfer's command (`tar -czf` of the step's paths, and the `ls -dt` of its deploys) as the shell there would: HOME is a
    peer home holding the checkout, so the peer's side of the step runs for real. Returns the checkout to fill."""
    home = b.t / "peer-home"
    Box.write(
        b.t / "bin" / "ssh",
        f'echo "$*" >> {b.t}/ssh-calls\ncat > /dev/null\nfor last; do :; done\ncase "$*" in *"tar -c"*|*"ls -dt"*|*cksum*) env HOME={home} sh -c "$last" ;; *) exit 0 ;; esac\n',
    )
    peer = home / "project" / "max-physical-lab" / "stewart-platform-2-0"
    peer.mkdir(parents=True)
    return peer


LOCKF = (
    Path(__file__).resolve().parent.parent / "tools" / "lockf.sh"
)  # the lock helper every tool takes its locks through


def hold_pull_lock(b: Box) -> subprocess.Popen[bytes]:
    """Another pull of this checkout holds its lock until release_pull_lock touches the lock-release file; returns once it holds it."""
    lock = b.repo / "design" / "out" / ".assets-pull.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    held = b.t / "lock-held"
    holder = subprocess.Popen(
        [
            "sh",
            str(LOCKF),
            "-k",
            str(lock),
            "sh",
            "-c",
            f"touch {held}; while [ ! -e {b.t / 'lock-release'} ]; do sleep 0.05; done",
        ]
    )
    path_appears(held, 20)
    return holder


def release_pull_lock(b: Box, holder: subprocess.Popen[bytes]) -> None:
    (b.t / "lock-release").touch()
    holder.wait(10)
