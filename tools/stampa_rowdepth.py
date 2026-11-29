"""Stamp A row depth (untracked): the true mesh signed distance (tools/stampa_transient.mesh_d, 20 mm margin) at each
refusal row's pose of a probe log, beside the row's proxy gap. Usage: uv run python -I tools/stampa_rowdepth.py LOG"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stampa_transient import mesh_d  # noqa: E402
from twin.space import Space  # noqa: E402


def main() -> None:
    seen = set()
    space = Space()
    try:
        for line in open(sys.argv[1]):
            if " x " not in line or " pose [" not in line:
                continue
            head = line.split(" | ")[0]
            a, b = (s.strip() for s in head.split(" x ", 1))
            pose = eval(line[line.rindex("pose ") + 5:])  # the probe's own list literal
            key = (a, b, tuple(pose))
            if key in seen:
                continue
            seen.add(key)
            gap = line.split(" | ")[2].strip()
            t = line.split(" | t ")[1].split(" | ")[0].strip() if " | t " in line else "?"
            print(f"{a} x {b} | t {t} | mesh d {mesh_d(space, pose):.4f} mm (<0 penetrating) | {gap}", flush=True)
    finally:
        space.close()


if __name__ == "__main__":
    main()
