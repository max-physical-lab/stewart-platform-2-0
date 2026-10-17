"""Climbs started again from symmetric images (design/space.mjs reseed).

A climb is a local optimum, and the machine's walls (a clearance that
bulges across a slide) stop one leg's task where its symmetric image got
past (legs 0→2→4 rotate into each other, 0↔1 mirror: space/symmetry.py).
Each objective is started again, up to ROUNDS times, from the images of
every certified result and every explorer node that reach farther for it
(the best SEEDS), by walking the image's path (a seed: the CAD is symmetric
only to millimetres, so the walk certifies it), until none does.
"""

from __future__ import annotations

from .symmetry import crank_at

SEEDS, ROUNDS, EPS = 1, 2, 2.0  # an image must beat the result by EPS (mm, deg)
EXPLORERS, EXPLORE_N = 6, 400  # random trees (space/explore.py) whose best nodes are seeds too


def worth(o: tuple, r: dict) -> float:
    kind, index, sign = o
    return sign * (r["pose"][index] if kind == "axis" else r["crankDeg"][index])


def image(g, r: dict) -> dict:
    return {"pose": g.pose(r["pose"]), "crankDeg": [crank_at(g, r["crankDeg"], i) for i in range(len(r["crankDeg"]))],
            "path": [g.pose(p) for p in r["path"]]}


def reseed(results: list, nodes: list, G: list, run_seeded, label, log=print) -> list:
    """results: one per objective ({objective, pose, crankDeg, path, …}); nodes:
    the explorers' ({pose, crankDeg, path}); run_seeded(objectives and seeds) ->
    their results, in order. -> results with each objective's best, then every
    seeded result (all certified: the extents take the farthest pose of any)."""
    results, pool, tried = list(results), [*results, *nodes], set()
    for rnd in range(1, ROUNDS + 1):
        jobs = []
        for n, best in enumerate(results):
            o = best["objective"]
            cands = [(m, g, image(g, r)) for m, r in enumerate(pool) for g in G if (n, m, g.name) not in tried]
            cands = [c for c in cands if worth(o, c[2]) > worth(o, best) + EPS]
            cands.sort(key=lambda c: -worth(o, c[2]))
            for m, g, im in cands[:SEEDS]:
                tried.add((n, m, g.name))
                jobs.append((n, o, pool[m], g, im))
        if not jobs:
            break
        found = run_seeded([(o, im["path"]) for _, o, _, _, im in jobs])
        for (n, o, r, g, im), x in zip(jobs, found):
            src = label(r["objective"]) if "objective" in r else "explore"
            x = {**x, "objective": o, "via": f"{src} via {g.name}"}
            log(f"round {rnd} {label(o):<9} from {x['via']}:".ljust(46)
                + f"{o[2] * worth(o, results[n]):9.3f} -> {o[2] * worth(o, x):9.3f} {x['ms'] / 1000:.1f} s")
            pool.append(x)
            if worth(o, x) > worth(o, results[n]):
                results[n] = x
    return results + [r for r in pool[len(results) + len(nodes):] if not any(r is b for b in results)]
