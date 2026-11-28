"""Stamp A shortcut check (untracked): the motion space's signature (space/pipeline.py's call) for the assets this
checkout's build and limits stages just wrote, against the signature recorded in the j5 motion_space.json."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.plant import ASSETS  # noqa: E402
from space.collide import CLEAR  # noqa: E402
from space.error import ERR  # noqa: E402
from space.pipeline import load_scene  # noqa: E402
from space.space import space_signature  # noqa: E402


def main() -> None:
    scene = load_scene()
    limits = json.loads((ASSETS / "joint_limits.json").read_text())
    got = space_signature(scene.rig, scene.catalog, limits, CLEAR, ERR)
    want = json.loads((ASSETS / "motion_space.json").read_text())["signature"]
    print(f"signature built here: {got}  recorded in motion_space.json: {want}  "
          f"{'EQUAL' if got == want else 'DIFFERENT'}")


if __name__ == "__main__":
    main()
