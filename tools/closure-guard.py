"""uv run python tools/closure-guard.py [--base REF] [--stamp-day]: fail if the diff touches a file of the stamped closure
union (rl/fit.py, host/delivery.py, space/limits.py, twin/build.py and every module they import: ~155 files).
An edit, a move or a delete there voids law.json, delivery.json and joint_limits.json and Plant refuses a stale build:
it is for a stamp day (--stamp-day: npm run assets re-run, the law re-stamped), never a side effect of another change.
The diff is the working tree against the merge-base with REF (default origin/main), untracked files included."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script: the repo root is not on the path
from source.closure import ROOT, imports

ROOTS = ("rl/fit.py", "host/delivery.py", "space/limits.py", "twin/build.py")


def git(*args: str) -> list[str]:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()


def main(argv: list[str]) -> int:
    base = argv[argv.index("--base") + 1] if "--base" in argv else "origin/main"
    base = git("merge-base", "HEAD", base)[0]
    touched = set(git("diff", "--name-only", base)) | set(git("ls-files", "--others", "--exclude-standard"))
    hit = sorted(touched & imports(ROOTS))
    if hit and "--stamp-day" not in argv:
        print(f"closure-guard: {len(hit)} files of the stamped closure union changed since {base[:8]}:\n  " + "\n  ".join(hit)
              + "\nrevert them, or run it with --stamp-day when re-stamping is the point.", file=sys.stderr)
        return 1
    print(f"closure-guard: ok ({len(imports(ROOTS))} closure files, {len(touched)} changed, {len(hit)} in it)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
