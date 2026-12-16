"""The strict-typing ratchet for web/ JavaScript (#160): the JS half of tools/strict_gate.py.

tsconfig.strict.json extends tsconfig.json with "strict": true and lists in "files" the web/ modules that pass strict.
Two checks, both with tsc:
  1. no error in a listed module (tsc also reports the modules a listed one imports: only the listed files are gated, since
     an unlisted module's strictness is its own business until it is listed);
  2. every candidate (a changed web/*.js, or with --all every web/ module) that is not listed and passes strict with
     0 errors has to be listed, so the list keeps every module that can be strict.

The list only grows by convention; this gate checks the two facts that make growth safe. No suppressions are added.

    uv run python -I tools/strict_gate_js.py [--all] [FILE ...]      (tools/lint.sh passes the changed web/*.js files)
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = "tsconfig.strict.json"
ERROR_HEAD = re.compile(r"^(\S.*?)\(\d+,\d+\): error ")  # tsc --pretty false: "<file>(12,3): error TS…"


def listed() -> list[str]:
    return list(json.loads((ROOT / CONFIG).read_text(encoding="utf-8"))["files"])


def all_modules() -> list[str]:
    return sorted(
        p.relative_to(ROOT).as_posix() for p in (ROOT / "web").rglob("*.js") if not {"assets", "vendor"} & set(p.parts)
    )  # web/assets: build output; web/vendor: vendored three library (tools/vendor-three.sh)


def tsc(config: str) -> list[str]:
    proc = subprocess.run(
        ["npx", "--no-install", "tsc", "-p", config, "--pretty", "false"], cwd=ROOT, capture_output=True, text=True
    )
    return proc.stdout.splitlines()


def errors_in(lines: list[str], targets: set[str]) -> dict[str, list[str]]:
    """-> {file: [tsc error lines]} for the target files; a config-level error (no file) is keyed by "(tsc)"."""
    hits: dict[str, list[str]] = {}
    for line in lines:
        m = ERROR_HEAD.match(line)
        if m and m.group(1) in targets:
            hits.setdefault(m.group(1), []).append(line)
        elif line.startswith("error TS"):
            hits.setdefault("(tsc)", []).append(line)
    return hits


def check_listed(files: list[str]) -> bool:
    """1: every listed module exists and has no error. -> True when it fails."""
    missing = [f for f in files if not (ROOT / f).is_file()]
    if missing:
        print(f"strict: listed in {CONFIG} but missing: {missing}", file=sys.stderr)
    hits = errors_in(tsc(CONFIG), set(files))
    for f, msgs in sorted(hits.items()):
        print(f"strict: {f} is listed but not strict-clean ({len(msgs)}):", file=sys.stderr)
        for m in msgs[:5]:
            print(f"  {m}", file=sys.stderr)
    return bool(missing) or bool(hits)


def check_candidates(candidates: list[str], files: list[str]) -> bool:
    """2: a candidate that passes strict must be listed. -> True when one does."""
    if not candidates:
        return False
    # A per-run file in ROOT ("extends" and "files" resolve against it): two lint runs at once must not share a name (#473).
    with tempfile.NamedTemporaryFile(
        "w", dir=ROOT, prefix="tsconfig.strict.", suffix=".tmp.json", encoding="utf-8"
    ) as cfgfile:
        cfgfile.write(
            json.dumps(
                {
                    "extends": "./tsconfig.json",
                    "compilerOptions": {"strict": True},
                    "files": sorted({*files, *candidates}),
                },
                indent=2,
            )
        )
        cfgfile.flush()
        lines = tsc(cfgfile.name)  # the file is removed when the block exits, on every path
    bad = errors_in(lines, set(candidates))
    if "(tsc)" in errors_in(lines, set()):
        sys.exit("strict: tsc reported a config-level error:\n" + "\n".join(lines[:20]))
    clean = [c for c in candidates if c not in bad]
    for f in clean:
        print(f"strict: {f} passes strict with 0 errors: add it to the files of {CONFIG}", file=sys.stderr)
    return bool(clean)


def main(argv: list[str]) -> int:
    all_files = "--all" in argv
    changed = [a for a in argv if a != "--all"]
    files = listed()
    pool = (
        all_modules()
        if all_files
        else [
            f
            for f in changed
            if f.startswith("web/") and f.endswith(".js") and not f.startswith("web/assets/") and (ROOT / f).is_file()
        ]
    )
    candidates = sorted({f for f in pool if f not in files})
    failed = check_listed(files) | check_candidates(candidates, files)
    print(
        f"strict (js): {len(files)} listed modules, {len(candidates)} candidates checked"
        + (" (failed)" if failed else ""),
        file=sys.stderr,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
