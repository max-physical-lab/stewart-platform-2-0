"""The console summary of a study's result (design/run.mjs's tables, ported)."""

from __future__ import annotations

import math

from space.jsjson import fixed, number

from .jsonout import stringify


def report(out: dict, spec: dict, path) -> None:
    names, b_name = list(spec["design"]["free"]), next(iter(spec["design"]["boundary"]))

    def fmt(r):
        if r.get("none"):
            return f"{'  '.join(f'{n} {number(r[n])}' for n in names)}: no valid boundary design"
        s = (f"{'  '.join(f'{n} {number(r['design'][n])}' for n in names)}  {b_name} {number(r['design'][b_name])}"
             f"  sMin {fixed(r['sMin'], 3)}  J {fixed(r['J'], 3)}  Q {fixed(r['Q'], 3)}")
        if r.get("rays") is not None:
            rise = r.get("rise")
            s += (f"  (lowest bound {fixed(r['ub'], 3)}, {r['rays']} certify rays on it"
                  + (f", β_C {number(abs(rise))} step{'s' if abs(rise) > 1 else ''} {'above' if rise > 0 else 'below'} the screen's" if rise else "")
                  + ")")
        return s

    def table(title, rows, n=None):
        n = n if n is not None else (12 if out.get("proxy") else math.inf)

        def v(r):
            return r[names[0]] if r.get("none") else r["design"][names[0]]
        shown = (sorted(rows, key=lambda r: -(r.get("Q") if r.get("Q") is not None else -math.inf)) if out.get("proxy")
                 else sorted(rows, key=v))
        print(f"{title}{f' (best {n} of {len(rows)} by Q)' if len(rows) > n else ''}:")
        for r in shown[:n] if n != math.inf else shown:
            print(f"  {fmt(r)}")
    L = spec["fidelity"]
    if out.get("proxy"):
        c = out["calibration"]
        print(f"\ncalibrated deciding pairs: {'; '.join(' × '.join(map(str, p)) for p in c['pairs']) or 'none'}")
        if c["misses"]:
            print(f"proxy misses: {'; '.join(' × '.join(map(str, p)) for p in c['misses'])}")
        if c["homeOnly"]:
            print(f"home-only pairs the proxy lacks (its home check is full): {'; '.join(' × '.join(map(str, p)) for p in c['homeOnly'])}")
        table(f"proxy ({L['proxy']['dirs'] + 12} rays)", out["proxy"])
    table(f"\nscreen ({L['screen']['dirs'] + 12} rays, refine {L['screen']['refine']})", out["screen"])
    table(f"certify ({L['certify']['dirs'] + 12} rays, refine {L['certify']['refine']})", out["certify"])
    dropped = [r for r in out["pruned"] if "bound" in r and not r.get("none")]
    none = [r for r in out["pruned"] if r.get("none")]
    rc = out["rayCount"]
    print(f"certificate: {len(out['certify'])} certified, {len(dropped)} dropped by their bound after "
          f"{sum(r['rays'] for r in dropped)} certify rays ({sum(1 for r in dropped if not r['rays'])} with none)"
          + (f", {len(none)} with no valid {b_name} at the certify level" if none else "")
          + f"; certify rays run {rc['run'].get('certify', 0)}, reused {rc['reused'].get('certify', 0)} (unrefined rays another level ran)")
    if out["boundViolations"]:
        print(f"bound premise broken: {stringify(out['boundViolations'])}")
    if out.get("atBound"):
        print(f"pick on the bound of: {', '.join(out['atBound'])} (widen and rerun)")
    if out.get("local") is False:
        print("screen search did not reach a local optimum")
    p = out["pick"]
    print(f"\npick: {stringify(p['design'])}  Q {fixed(p['Q'], 3)}  J {fixed(p['J'], 3)}  sMin {fixed(p['sMin'], 3)}  (ties: {len(out['tied'])})"
          if p else "\nno valid design")
    w = out["wall"]
    parts = ", ".join(f"{k} {fixed(v / 1000, 1)}" for k, v in w.items() if k != "total")
    print(f"wall {fixed(w['total'] / 1000, 1)} s ({parts}), cpu {fixed(out['cpuMs'] / 1000, 0)} s "
          f"(workers busy {fixed(out['busyMs'] / 1000, 0)} s) -> {path}")
