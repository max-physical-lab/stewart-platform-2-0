"""The variants of one queued line: python tune/lines.py I OF -> names. Line 0 has the base, its A/A draws and the ties; the others every number at half and at double, and every cut."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cuts import CUTS
from table import N

SKIP = {"u", "SPLITS"}  # (e, v and u: two of the three; the splits are a list, not a size)
UP = {"NEAR_MM"}  # (not doubled: a test asks for 10 mm)


def variants():
    ties = [f"cut:{c}" for c in CUTS if c.startswith("tie_") or c == "lag26"]
    first = ["base", *(f"base~{k}" for k in range(1, 7)), *ties]
    rest = [f"cut:{c}" for c in CUTS if f"cut:{c}" not in ties]
    for free in (True, False):
        rest += [f"{n.id}x{x}" for n in N if n.free is free and n.id not in SKIP for x in ("0.5", "2") if not (x == "2" and n.id in UP)]
    return first, rest


if __name__ == "__main__":
    i, of = int(sys.argv[1]), int(sys.argv[2])
    first, rest = variants()
    k = -(-len(rest) // (of - 1))
    print(*(first if i == 0 else rest[(i - 1) * k : i * k]))
