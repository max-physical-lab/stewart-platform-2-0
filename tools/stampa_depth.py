"""Stamp A depth check (untracked): for each refusal row of a probe log (" x " lines with a pose), the mesh distance the
space engine reports at that platform pose (twin/space.py report: d = -depth for contacts, space/depth.py: a lower
bound, 0 for faces crossing with no vertex inside), for the named pair. Usage: uv run python -I tools/stampa_depth.py LOG"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.space import Space  # noqa: E402


def rows(path: str):
    seen = set()
    for line in open(path):
        if " x " not in line or " pose [" not in line:
            continue
        head = line.split(" | ")[0].strip()
        if not head or " x " not in head:
            continue
        a, b = (s.strip() for s in head.split(" x ", 1))
        pose = json.loads(line[line.rindex("pose ") + 5:])
        key = (a, b, tuple(pose))
        if key in seen:
            continue
        seen.add(key)
        yield a, b, pose, line.strip()[:140]


def main() -> None:
    space = Space()
    try:
        for a, b, pose, text in rows(sys.argv[1]):
            rep = space.report(pose)
            hit = [p for p in rep.get("pairs", []) if {p["a"], p["b"]} == {a, b}]
            if hit:
                print(f"{a} x {b} | report d {hit[0]['d']:.3f} mm (<0 penetrating) | pairs {len(rep['pairs'])} | {text}")
            else:
                print(f"{a} x {b} | not in report (apart beyond margin, or reach) | {text}")
    finally:
        space.close()


if __name__ == "__main__":
    main()
