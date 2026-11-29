"""tools/assets-fresh.py [assets-dir]: are web/assets (default: this checkout's) built from this checkout's inputs?

One line on stdout: `fresh`, `stale` (a recorded input or term differs now, named with the command that remakes it) or
`unknown` (no build record: made before source/provenance.py, or never built). Exit 0 fresh, 1 stale, 2 unknown.

The record is source/provenance.py's (web/assets/provenance.json, written by each producer): the build's STEPs, plate design,
materials and hardware, and each product's inputs and terms. Its rule is kept: a code change under a producer is not
staleness (an output-neutral edit must not throw away an hour of build), it is only noted. uv.lock is not part of the record:
twin/build.py (a closure root) records its own inputs, and this tool does not invent a second record beside it.

felix-run (tools/felix-run.sh assets_) ships this checkout's assets to felix only when this says fresh; where.sh shows it.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from source import provenance  # noqa: E402  (the repo root is put on the path above)


def verdict(assets: Path) -> tuple[int, str]:
    """(exit code, the one line) for the assets in `assets`, judged by the record beside them."""
    if not assets.is_dir():
        return 2, f"unknown: {assets} does not exist (npm run assets builds it)"
    record = assets / "provenance.json"
    doc = provenance.read(record)
    if "build" not in doc:
        return 2, (f"unknown: no build record in {assets.name}/provenance.json (made before source/provenance.py, "
                   f"or never built): run `npm run assets`")
    changed, notes = [], []
    for product, entry in sorted(doc.items()):
        terms = None
        if product in provenance.TERMS:
            mod, fn = provenance.TERMS[product].split(":")
            terms = getattr(importlib.import_module(mod), fn)()
        why = provenance.stale(product, None, terms, record)
        if why:
            changed.append(f"{product} ({', '.join(why)}; run `{entry['rerun']}`)")
        elif provenance.code(entry["roots"]) != entry["code"]:
            notes.append(product)
    if changed:
        return 1, "stale: " + "; ".join(changed)
    note = f" (code changed since the build, not stale: {', '.join(notes)})" if notes else ""
    return 0, f"fresh: built at {doc['build']['commit']}{note}"


def main(argv: list[str]) -> int:
    code, line = verdict(Path(argv[1]) if len(argv) > 1 else ROOT / "web" / "assets")
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
