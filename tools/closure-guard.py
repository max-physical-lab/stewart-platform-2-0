"""uv run python tools/closure-guard.py [--base REF] [--stamp-day] [--count]: --count prints the closure size and exits 0 (no check); fail if the diff touches a file of the stamped closure
union (rl/fit.py, host/delivery.py, space/limits.py, twin/build.py and every module they import: ~155 files).
An edit, a move or a delete there voids law.json, delivery.json and joint_limits.json and Plant refuses a stale build:
it is for a stamp day (--stamp-day: npm run assets re-run, the law re-stamped), never a side effect of another change.
The diff is the working tree against the merge-base with REF (default origin/main), untracked files included, renames
read as a delete plus an add (`--no-renames`). The closure is the union of the one AT the merge-base (so a closure file
the branch deleted or moved out is still in it) and the working tree's (a file the branch moved into it).
tools/lint.sh runs it as the third merge-gate step."""

import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script: the repo root is not on the path
from source.closure import ROOT, _direct  # pyright: ignore[reportPrivateUsage] — the per-root walker; closure.py is itself stamped (no edits)

ROOTS = ("rl/fit.py", "host/delivery.py", "space/limits.py", "twin/build.py")


def git(repo: Path, *args: str) -> list[str]:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.splitlines()


def closure(root: Path, roots: tuple[str, ...]) -> set[str]:
    """The files `roots` import, and themselves, transitively, read under `root` (source.closure.imports for any tree)."""
    _direct.cache_clear()  # keyed by (root, file): a tree edited between two calls must be read again
    seen, todo = set(), list(roots)
    while todo:
        f = todo.pop()
        if f not in seen and (root / f).exists():
            seen.add(f)
            todo.extend(_direct(root, f))
    return seen


def closure_at(repo: Path, rev: str, roots: tuple[str, ...]) -> set[str]:
    """The closure as of commit `rev`: its .py files extracted to a temp dir (git archive, no checkout of the repo)."""
    with tempfile.TemporaryDirectory(prefix="closure-guard-") as tmp:
        tar = subprocess.Popen(["git", "archive", "--format=tar", rev, "--", "*.py"], cwd=repo, stdout=subprocess.PIPE)
        assert tar.stdout is not None
        with tarfile.open(fileobj=tar.stdout, mode="r|") as members:
            members.extractall(tmp, filter="data")
        if tar.wait():
            raise RuntimeError(f"git archive {rev} failed")
        return closure(Path(tmp), roots)


def run(repo: Path, roots: tuple[str, ...], base_ref: str, stamp_day: bool) -> int:
    try:
        base = git(repo, "merge-base", "HEAD", base_ref)[0]
    except (subprocess.CalledProcessError, IndexError):
        print(f"closure-guard: no merge-base of HEAD and {base_ref} (git fetch? --base REF)", file=sys.stderr)
        return 2
    touched = set(git(repo, "diff", "--name-only", "--no-renames", base)) | set(git(repo, "ls-files", "--others", "--exclude-standard"))
    union = closure_at(repo, base, roots) | closure(repo, roots)
    hit = sorted(touched & union)
    if hit and not stamp_day:
        print(f"closure-guard: {len(hit)} files of the stamped closure union changed since {base[:8]}:\n  " + "\n  ".join(hit)
              + "\nrevert them, or run it with --stamp-day when re-stamping is the point.", file=sys.stderr)
        return 1
    print(f"closure-guard: ok ({len(union)} closure files, {len(touched)} changed, {len(hit)} in it)")
    return 0


def main(argv: list[str]) -> int:
    if "--count" in argv:  # the closure union's size (tests/test_closure_guard.py asserts it against closure())
        print(len(closure(ROOT, ROOTS)))
        return 0
    base = argv[argv.index("--base") + 1] if "--base" in argv else "origin/main"
    return run(ROOT, ROOTS, base, "--stamp-day" in argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
