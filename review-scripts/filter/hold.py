"""One target held 12 s: does the ball that friction holds ever arrive, and how far off does it stay."""
import json, math, sys
from pathlib import Path
import numpy as np
import rv
if __name__ == "__main__":
    js = []
    for name, lean, truth in (("1.8 tennis", 1.8, "tennis"), ("1.8 brk5", 1.8, "tennis:roll_s=2.93e-3"), ("1.8 rand", 1.8, None), ("3.5 rand", 3.5, None)):
        for s in range(700, 730):
            a = s * 2.4; js += rv.pair(name, [s], level=[lean * math.cos(a), lean * math.sin(a)], truth=truth or f"rand:{s}", n=1, every=12., late=.04)
    rv.main(js, sys.argv[1], 4); rv.table(json.loads(Path(sys.argv[1]).read_text()))
