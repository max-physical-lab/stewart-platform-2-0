"""The push gate's asset check (docs/unify-plan 00 §13 X2): the same refusals a Plant makes, asked before any test is selected or shipped.

A test that loads the plant is refused, in this order, by plant/plant.py Plant.__init__:
  1. the motion space: _constrained(xml) — stewart.xml's motion_space stamp is motion_space.json's signature (`npm run space`);
  2. the build: source.provenance.check("build") — content hashes of its inputs (`npm run assets`);
then a session (tests/session.py, the planner's chatter budget) by host/delivery.py spread():
  3. the delivery: delivery.json measured on this timing model — the G474 firmware's every line, the plant, the link (`npm run delivery`).
A firmware commit makes 3 stale: its own gate then says so once, instead of every plant test erroring (11-30/12-01: 100+ per run).
This asks the same functions, so the gate trips exactly when the test would, and it names which check refused and its command.
No mtime anywhere: a checkout that touches files without changing them is not stale.

    uv run python -m source.assetsfresh     # 0 fresh | 1 refused: one line on stderr naming the check and the fix
"""

from __future__ import annotations

import sys
from pathlib import Path

from source import provenance


def stale(xml: Path | None = None) -> str | None:
    """None when a Plant on `xml` (default: the built assets' stewart.xml) would load; else the one line the gate prints."""
    from plant import plant  # the runtime's own checks (mujoco loads here, as it would in the tests)

    xml = Path(xml) if xml is not None else plant.ASSETS / "stewart.xml"
    if not xml.is_file():
        return f"no built assets: {xml} missing (`npm run assets`, or sh tools/run.sh it on felix)"
    try:
        plant._constrained(xml)
    except RuntimeError as e:
        return f"stale assets (check: motion space, plant/plant.py _constrained): {e}"
    try:
        provenance.check("build", path=xml.parent / "provenance.json")
    except RuntimeError as e:
        return f"stale assets (check: build content hashes, source/provenance.py): {e}"
    if xml.parent == plant.ASSETS:  # (the delivery is the built assets' own: another model's xml has none)
        from host import delivery
        try:
            delivery.spread()
        except RuntimeError as e:
            return f"stale assets (check: delivery, host/delivery.py; `npm run delivery`, or sh tools/run.sh 4 npm run delivery on felix): {e}"
    return None


def main() -> int:
    line = stale()
    if line is None:
        return 0
    print(line, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
