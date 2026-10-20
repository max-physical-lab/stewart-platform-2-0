"""lint's baseline guard: .basedpyright/baseline.json may only shrink. It holds the type errors that existed when
basedpyright came; an entry added since origin/main is a hit someone recorded instead of fixing. Once the file is
empty (the goal), `n > 0` is the whole rule."""

import json
import subprocess
import sys


def entries(text: str) -> int:
    return sum(len(v) for v in json.loads(text)["files"].values())


now = entries(open(".basedpyright/baseline.json").read())
main = subprocess.run(["git", "show", "origin/main:.basedpyright/baseline.json"], capture_output=True, text=True)
before = entries(main.stdout) if main.returncode == 0 else now  # no origin/main to compare: nothing to say
if now > before:
    sys.exit(f"lint: the baseline grew ({before} -> {now} entries): fix the type error, do not record it")
print(f"lint: baseline {now} entries (origin/main: {before})", file=sys.stderr)
