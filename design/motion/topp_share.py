"""The budget check of the relaxed TOPP-RA profiles (M5): relaxed.py's model drops the drive's power ceiling (p_max/(N|q̇|)) and
chatter, so its profiles are only an upper bound on the time gain if they also stay inside the budget. This measures each
relaxed TOPP profile (the 24 straight legs of the 12 roundtrips, out and back, at the three caps) with common.sample_metrics,
the budget's own torque share, and reports how many legs exceed 1. Writes out/topp_share.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import relaxed  # noqa: E402
from common import sample_metrics  # noqa: E402
from smooth import topp_reference  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def main() -> None:
    M = common.load_model()
    home = np.zeros(6)
    out = {"caps": relaxed.caps(M), "legs": {}, "share_max": {}, "n_over_1": {}}
    for cname, cap in relaxed.caps(M).items():
        shares = []
        for name, e in common.roundtrips():
            for leg, (a, b) in (("out", (home, e)), ("back", (e, home))):
                ref = topp_reference(M, a, b, cap)
                if ref is None:
                    out["legs"][f"{name}:{leg}:{cname}"] = None
                    continue
                t, qr, qd, qdd, pose = ref
                m = sample_metrics(M, pose, qr, qd, qdd)
                out["legs"][f"{name}:{leg}:{cname}"] = {"torque_share": m["torque_share"], "T": float(t[-1])}
                shares.append(m["torque_share"])
        out["share_max"][cname] = float(max(shares)) if shares else None
        out["n_over_1"][cname] = f"{sum(s > 1 for s in shares)} of {len(shares)}"
        print(cname, "max budget share", out["share_max"][cname], "legs over 1:", out["n_over_1"][cname], flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / "topp_share.json").write_text(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
