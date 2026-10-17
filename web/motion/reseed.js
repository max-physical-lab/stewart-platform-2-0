// A climb is a local optimum, and the machine's walls (a clearance that
// bulges across a slide) stop one leg's task where its symmetric image got
// past (legs 0→2→4 rotate into each other, 0↔1 mirror: symmetry.js). Each
// objective is started again, up to `rounds` times, from the images of every
// certified result and every explorer node that reach farther for it (the best
// `seeds`), by running it from the image's path (extreme.js), until none does.
// results: the first round's certified results [{objective, pose, crankDeg, path, …}],
// nodes: explorer nodes [{pose, crankDeg, path}] (uncertified; seeds only).
// run({objective, seed}) -> a result (design/space.mjs: a pool task).
// -> every certified result, those a better one replaced too: the extents and
// the crank envelope take the farthest pose of any.
export const worth = (o, r) => (o.kind === 'axis' ? o.sign * r.pose[o.index] : o.sign * r.crankDeg[o.index]);

export async function reseed(results, nodes, { symmetries, crankAt, run, seeds = 1, rounds = 2, eps = 2, log = () => {} }) {
  const image = (g, r) => ({ pose: g.pose(r.pose), crankDeg: r.crankDeg.map((_, i) => crankAt(g, r.crankDeg, i)), path: r.path.map(g.pose) });
  const best = [...results], all = [...results], seen = [...results, ...nodes], tried = new Set();
  for (let round = 1; round <= rounds; round++) {
    const jobs = best.flatMap((b, n) => {
      const o = b.objective;
      return seen.flatMap((r, m) => symmetries.map((g) => ({ r, m, g, im: image(g, r) })))
        .filter(({ m, g, im }) => !tried.has(`${n}:${m}:${g.name}`) && worth(o, im) > worth(o, b) + eps)
        .sort((a, c) => worth(o, c.im) - worth(o, a.im)).slice(0, seeds)
        .map(({ r, m, g, im }) => { tried.add(`${n}:${m}:${g.name}`); return { n, o, r, g, im }; });
    });
    if (!jobs.length) break;
    const found = await Promise.all(jobs.map(({ n, o, r, g, im }) => run({ objective: o, seed: im.path }).then((x) => {
      log({ round, objective: o, from: r.objective, via: g.name, before: best[n], after: x });
      return { n, x: { objective: o, ...x } };
    })));
    for (const { n, x } of found) {
      all.push(x);
      seen.push(x);
      if (worth(x.objective, x) > worth(x.objective, best[n])) best[n] = x;
    }
  }
  return all;
}
