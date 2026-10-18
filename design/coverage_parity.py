"""Coverage parity of two studies of the same designs and rays (two
design.study results; tests/test_coverage_parity.py holds one to the JS
study.mjs's frozen answers): per design and ray, the reach s and the stop.

    uv run python -m design.coverage_parity <a.json|.jsonl> <b.json|.jsonl> [--json out.json]

Both walk the same samples (s in STEP, then the same bisections), so a ray's
s differs only where a sample's verdict does: listed with both stops. Stops
compare by type, class and, for collisions and clearances, the pair (a, b
unordered); a clearance's d to D. σ_min and κ compare relative to SIGMA.
Also each side's wall time per design (ms; the first design of a worker
carries its setup). Exit 1 if any ray or verdict differs.
"""

from __future__ import annotations

import json
import sys

from .cli import design_key, read_results

D, SIGMA = 1e-4, 1e-9  # mm; relative


def _stop(st):
    if not st:
        return None
    pair = tuple(sorted((st.get("a") or "", st.get("b") or "")))
    return (st["type"], st["cls"], st.get("kind"), pair, tuple(st.get("legs") or ()), st.get("leg"), st.get("joint"))


def compare(A: list, B: list) -> dict:
    a = {design_key(x["design"]): x for x in A if "rays" in x}
    b = {design_key(x["design"]): x for x in B if "rays" in x}
    common = [k for k in a if k in b]
    rays, diffs, worst_d, worst_sig, ms = 0, [], 0.0, 0.0, {"a": [], "b": []}
    for k in common:
        x, y = a[k], b[k]
        ms["a"].append(x.get("ms"))
        ms["b"].append(y.get("ms"))
        for f in ("valid", "faults", "refine", "sMin", "sMean"):
            if x.get(f) != y.get(f):
                diffs.append({"design": k, "field": f, "a": x[f], "b": y[f]})
        if abs(x["plateRadius"] - y["plateRadius"]) > D:  # float32 meshes (JS) vs exact rest moves: 1e-5
            diffs.append({"design": k, "field": "plateRadius", "a": x["plateRadius"], "b": y["plateRadius"]})
        for f in ("sigmaMinWorst", "kappaWorst"):
            rel = abs(x[f] - y[f]) / max(abs(y[f]), 1e-300)
            worst_sig = max(worst_sig, rel)
            if rel > SIGMA:
                diffs.append({"design": k, "field": f, "a": x[f], "b": y[f]})
        homes = [(x["home"]["violation"], y["home"]["violation"])]
        for n, (rx, ry) in enumerate(zip(x["rays"], y["rays"], strict=True)):
            rays += 1
            if max(abs(u - v) for u, v in zip(rx["dir"], ry["dir"])) > 1e-12:
                raise ValueError(f"{k} ray {n}: other directions")
            same_stop = _stop(rx["stop"]) == _stop(ry["stop"])
            if rx["stop"] and ry["stop"] and rx["stop"]["type"] == "clearance" == ry["stop"]["type"]:
                worst_d = max(worst_d, abs(rx["stop"]["d"] - ry["stop"]["d"]))
                same_stop = same_stop and abs(rx["stop"]["d"] - ry["stop"]["d"]) <= D
            if rx["s"] != ry["s"] or not same_stop:
                diffs.append({"design": k, "ray": n, "dir": rx["dir"], "s": [rx["s"], ry["s"]],
                              "stop": [rx["stop"], ry["stop"]]})
        for hx, hy in homes:
            if _stop(hx) != _stop(hy):
                diffs.append({"design": k, "home": [hx, hy]})
    return {"designs": len(common), "rays": rays, "diffs": diffs, "worstClearance": worst_d, "worstSigma": worst_sig,
            "ms": ms, "only": sorted(set(a) ^ set(b))}


def main(argv: list) -> int:
    out = None
    if "--json" in argv:
        i = argv.index("--json")
        out, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    if len(argv) != 2:
        sys.exit(__doc__)
    r = compare(read_results(argv[0]), read_results(argv[1]))
    tot = lambda v: sum(t for t in v if t is not None)  # noqa: E731
    print(f"{r['designs']} designs, {r['rays']} rays: {len(r['diffs'])} differences; "
          f"clearance stops within {r['worstClearance']:.1e} mm, σ/κ within {r['worstSigma']:.1e}")
    print(f"wall: a {tot(r['ms']['a'])} ms, b {tot(r['ms']['b'])} ms over the common designs")
    if r["only"]:
        print(f"in one study only: {r['only']}")
    for x in r["diffs"][:40]:
        print(" ", json.dumps(x))
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(r, fh, indent=1)
    return 1 if r["diffs"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
