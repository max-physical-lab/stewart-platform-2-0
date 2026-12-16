"""Every file the repo derives from its own code, written by one command: the single owner of "regenerate the fixtures" (#1027).

    sh tools/regen.sh            write every derived file that differs (names the ones it changed)
    sh tools/regen.sh --check    change nothing; one line naming the stale files, rc 1 (tools/lint.sh, tests/test_regen.py)
    sh tools/regen.sh --list     the table: each generator and the files it writes

A generator is a module with `generated() -> {repo-relative path: text}` that reads the host's own code, never a hand-made copy; the table below is
the whole list. A new derived file adds its generator here and nowhere else: the stale test, the lint step, the merge queue's `land.regen` and the
merge driver for these files (.gitattributes) all read this one table. Not in it, on purpose: tests/goldens (per-platform, recorded with
`--force-regen`, reviewed), the built products under web/assets (`npm run assets`: minutes), docs/mechanics.md's table (`mech/doctable.py --write`,
numbers within a tolerance, needs the built servo fit).
"""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GENERATORS = (  # (module, what it is)
    (
        "tests.test_handler_registry",
        "the page's hello rows, in three page orders (the JS tests build their messages from them)",
    ),
    ("tests.test_verbs_parity", "the verb table as the page reads it"),
    ("tests.test_power_can_fixture", "the reboot rows and the host's give-up time the page's tests pin"),
    ("tests.test_power_states", "the power-state vocabulary and its guards"),
    ("tests.refusal_fixture", "the host's refusals as the page receives them"),
    ("tests.g474c.vectors", "the firmware unit tests' header made from the golden frames"),
)


def generate(root: Path | None = None) -> dict[str, tuple[str, str]]:
    """{path: (generator module, the text it must have)} over the whole table."""
    root = root or ROOT
    sys.path.insert(0, str(root))
    out: dict[str, tuple[str, str]] = {}
    for module, _ in GENERATORS:
        for path, text in importlib.import_module(module).generated().items():
            assert path not in out, f"{path} is written by {out[path][0]} and {module}: one owner each"
            out[path] = (module, text)
    return out


def stale(root: Path | None = None) -> list[str]:
    """The files whose text is not what their generator makes now (a missing file is stale)."""
    root = root or ROOT
    return [p for p, (_, text) in generate(root).items() if not (root / p).is_file() or (root / p).read_text() != text]


def write(root: Path | None = None) -> list[str]:
    """Write the stale files; the paths it wrote."""
    root = root or ROOT
    want = generate(root)
    changed = stale(root)
    for p in changed:
        (root / p).write_text(want[p][1])
    return changed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="regen", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--check", action="store_true", help="change nothing: name the stale files, rc 1")
    ap.add_argument("--list", action="store_true", help="the table of generators and their files")
    a = ap.parse_args(argv)
    if a.list:
        files: dict[str, list[str]] = {}
        for p, (m, _) in generate().items():
            files.setdefault(m, []).append(p)
        for m, what in GENERATORS:
            print(f"{m}: {what}\n    " + "\n    ".join(files.get(m, [])))
        return 0
    if a.check:
        bad = stale()
        if bad:
            print(f"stale generated files: {', '.join(bad)}: run `sh tools/regen.sh`")
        return 1 if bad else 0
    done = write()
    print(("regenerated: " + ", ".join(done)) if done else "regen: every generated file is current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
