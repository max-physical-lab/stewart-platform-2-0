"""Climbs started again from symmetric images (was the retired JS reseed).

A climb is a local optimum, and the machine's walls (a clearance that
bulges across a slide) stop one leg's task where its symmetric image got
past (legs 0→2→4 rotate into each other, 0↔1 mirror: space/symmetry.py).
Each objective is started again, up to ROUNDS times, from the images of
every certified result and every explorer node that reach farther for it
(the best SEEDS), by walking the image's path (a seed: the CAD is symmetric
only to millimetres, so the walk certifies it), until none does. A seed whose walk
is one a result already made is not run (same_walk).
"""

from __future__ import annotations

import numpy as np

from .symmetry import crank_at

SEEDS, ROUNDS, EPS = 1, 2, 2.0  # an image must beat the result by EPS (mm, deg)
EXPLORERS, EXPLORE_N = 6, 400  # random trees (space/explore.py) whose best nodes are seeds too
SAME = 1e-6  # mm, deg: the same point, as two symmetries composed give it


def worth(o: tuple, r: dict) -> float:
    kind, index, sign = o
    return sign * (r["pose"][index] if kind == "axis" else r["crankDeg"][index])


def image(g, r: dict) -> dict:
    """g's image of a result or node, its pose and cranks (the path only for a seed)."""
    return {"pose": g.pose(r["pose"]), "crankDeg": [crank_at(g, r["crankDeg"], i) for i in range(len(r["crankDeg"]))]}


def name(r: dict, label) -> str:
    """Which result or node (a seeded result names what it came from; the pipeline labels every node)."""
    if "label" in r:
        return r["label"]
    if "objective" not in r:
        return "explore"
    return label(r["objective"]) + (f" ({r['via']})" if "via" in r else "")


def same_walk(seed: list, done: dict) -> bool:
    """`seed`'s walk is the one that made `done`: done's was cut on the way to the last point of done["walk"], and seed is the same up to
    there, so it stops where that one did and the climb from there is the same computation."""
    walk = done.get("walk")
    return bool(walk) and len(seed) >= len(walk) and np.allclose(seed[: len(walk)], walk, rtol=0, atol=SAME)


def _jobs(results: list, pool: list, G: list, tried: set, seeds: int, rnd: int, label, log) -> list:
    """A round's seeded climbs, [(objective's index, objective, source, g, seed path)]: each objective's best `seeds` images not yet tried,
    less those whose walk is already a result's."""
    jobs, ims = [], {(m, g.name): image(g, r) for m, r in enumerate(pool) for g in G}  # once a round
    for n, best in enumerate(results):
        o = best["objective"]
        cands = [(m, g, ims[m, g.name]) for m, r in enumerate(pool) for g in G if (n, m, g.name) not in tried]
        cands = [c for c in cands if worth(o, c[2]) > worth(o, best) + EPS]
        cands.sort(key=lambda c: -worth(o, c[2]))
        for m, g, _ in cands[:seeds]:
            tried.add((n, m, g.name))
            seed = [g.pose(p) for p in pool[m]["path"]]
            done = next((r for r in pool if r.get("objective") == o and same_walk(seed, r)), None)
            if done is None:
                jobs.append((n, o, pool[m], g, seed))
            else:
                log(f"round {rnd} {label(o):<9} from {name(pool[m], label)} via {g.name}: the walk of {name(done, label)} again, not run")
    return jobs


def reseed(results: list, nodes: list, G: list, run_seeded, label, log=print, seeds: int = SEEDS, rounds: int = ROUNDS) -> list:
    """results: one per objective ({objective, pose, crankDeg, path, …}); nodes:
    the explorers' ({pose, crankDeg, path}); run_seeded(objectives and seeds) ->
    their results, in order. -> results with each objective's best, then every
    other result, seeded or replaced (all certified: the extents take the farthest
    pose of any)."""
    results, pool, tried = list(results), [*results, *nodes], set()
    for rnd in range(1, rounds + 1):
        jobs = _jobs(results, pool, G, tried, seeds, rnd, label, log)
        if not jobs:
            break
        found = run_seeded([(o, seed, worth(o, results[n])) for n, o, _, _, seed in jobs])  # EXPERIMENT #949: and what it has to beat
        for (n, o, r, g, _), x in zip(jobs, found, strict=True):
            x = {**x, "objective": o, "via": f"{name(r, label)} via {g.name}"}
            log(
                f"round {rnd} {label(o):<9} from {x['via']}:".ljust(46)
                + f"{o[2] * worth(o, results[n]):9.3f} -> {o[2] * worth(o, x):9.3f} {x['ms'] / 1000:.1f} s"
            )
            pool.append(x)
            if worth(o, x) > worth(o, results[n]):
                results[n] = x
    return results + [r for r in pool if "objective" in r and not any(r is b for b in results)]
