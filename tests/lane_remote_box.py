"""The fake box that tests/test_lane_remote*.py forward to: `ssh`, `aws` and `curl` on PATH answer the way
the real box does, and Box is a scratch checkout with its cloud state dir. No AWS call is made."""

import os
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REMOTE = ROOT / "tools" / "lane-remote.sh"

FAKE_SSH = r'''#!/bin/bash
cmd="${@: -1}"; [ "$cmd" != --all ] || cmd=nproc  # `nproc --all`: the last word is --all
echo "$cmd" >> "$FAKE_DIR/log"
count() { echo x >> "$FAKE_DIR/n.$1"; }  # appends are atomic; a read-modify-write lost counts when forwards ran at once
case $cmd in
  nproc) if [ -e "$FAKE_DIR/ready" ] || [ -z "${FAKE_BOOT:-}" ]; then echo 8; else exit 255; fi ;;
  *HAVE-CODE*) cat > /dev/null; [ -z "${FAKE_SHIP_FAIL:-}" ] || { sleep "$FAKE_SHIP_FAIL"; touch "$FAKE_DIR/shipdone"; exit 1; }
    echo HAVE-CODE; if [ -n "${FAKE_ASSETS:-}" ] && [ ! -d "$FAKE_DIR/boxhome/assets/$(echo "$cmd" | sed -n "s,.*\[ -d assets/\([0-9a-f]*\) \].*,\1,p" | head -1)" ]; then echo NEED-ASSETS; else echo HAVE-ASSETS; fi ;;
  "sh -c '#cloud-store"*) export HOME=$FAKE_DIR/boxhome; mkdir -p "$HOME"  # the real store script, run in a scratch HOME
    case $cmd in *" store put "*) count upload  # a box that takes no bytes for a while; a TERM (the stall watchdog's kill) takes the sleep with it, as a real ssh's death would
      sleep "${FAKE_UPLOAD_SECS:-0}" >/dev/null 2>&1 </dev/null & trap 'kill $!; exit 143' TERM; wait $! ;; esac
    eval "$cmd" ;;
  *"-- run "*) cat > /dev/null; count run; eval "${FAKE_RUN_HOOK:-:}"; echo "job output"; exit "${FAKE_RUN_EXIT:-0}" ;;
  *"-- status "*) cat > /dev/null; s=$(head -1 "$FAKE_DIR/status"); [ "$(wc -l < "$FAKE_DIR/status")" -le 1 ] || sed -i.bak 1d "$FAKE_DIR/status"; echo "$s" ;;
  *"-- back "*) cat > /dev/null; count back
    [ "$(wc -l < "$FAKE_DIR/n.back")" -gt "${FAKE_BACK_FAIL:-0}" ] || exit 255
    tar -C "$FAKE_DIR/back" -cf - . ;;
  *) cat > /dev/null ;;
esac
'''
FAKE_AWS = r'''#!/bin/bash
case "$*" in
  *describe-instances*) printf 'i-test\t192.0.2.1\t%s\n' "$FAKE_LAUNCH" ;;
esac
'''

def git(repo: Path, *a: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True)


class Box:
    """A scratch checkout, a fake HOME with a key, fake ssh/aws/curl, and the cloud state dir."""

    def __init__(self, tmp: Path, *, alive: bool = True):
        self.tmp = tmp
        self.repo = tmp / "repo"
        self.repo.mkdir()
        self.fake = tmp / "fake"
        (self.fake / "back").mkdir(parents=True)
        (self.fake / "back" / ".sp2-mark").write_text("")
        (self.fake / "status").write_text("NOTSTARTED\n")
        (tmp / "home" / ".secrets").mkdir(parents=True)
        (tmp / "home" / ".secrets" / "sp2-cloud.pem").write_text("k")
        bin_ = tmp / "bin"
        bin_.mkdir()
        for name, body in (("ssh", FAKE_SSH), ("aws", FAKE_AWS), ("curl", "#!/bin/sh\necho 198.51.100.7\n")):
            (bin_ / name).write_text(body)
            (bin_ / name).chmod(0o755)
        self.state = tmp / "state"
        self.state.mkdir()
        (self.state / "lane").write_text("i-test 192.0.2.1\n")
        if alive:
            (self.state / "alive").touch()
        self.fb = tmp / "fb"
        self.fb.write_text("")
        git(self.repo, "init", "-q")
        (self.repo / "a.txt").write_text("a\n")
        git(self.repo, "add", "a.txt")
        git(self.repo, "commit", "-qm", "a")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("SP2_", "FAKE_"))} | {
            "HOME": str(tmp / "home"), "PATH": f"{bin_}:{os.environ['PATH']}", "TMPDIR": str(tmp),
            "SP2_CLOUD_STATE": str(self.state), "FAKE_DIR": str(self.fake), "SP2_LANE_POLL": "1",
            "FAKE_LAUNCH": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 3600)),
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    def popen(self, *cmd: str, **env) -> subprocess.Popen:
        return subprocess.Popen(["bash", str(REMOTE), str(self.fb), "1", *cmd], env=self.env | env, cwd=self.repo,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def run(self, *cmd: str, **env) -> tuple[int, str, str]:
        r = self.popen(*cmd, **env)
        _, err = r.communicate(timeout=60)
        return r.returncode, self.fb.read_text().strip(), err

    def count(self, what: str) -> int:
        p = self.fake / f"n.{what}"
        return len(p.read_text().splitlines()) if p.exists() else 0

    def put_back(self, name: str, text: str) -> None:
        (self.fake / "back" / name).write_text(text)

    def with_tests(self) -> None:
        shutil.copytree(ROOT / "tests", self.repo / "tests", ignore=shutil.ignore_patterns("__pycache__", "*.mjs"))
        (self.repo / "tests" / "test_timing_fixture.py").write_text("import pytest\n\npytestmark = pytest.mark.timing\n")  # an RTF test file: stays here
