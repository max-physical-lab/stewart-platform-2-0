// Boundary tracking: the smallest valid index of a validity predicate on the
// lattice 0..K-1 of the boundary variable, taken as monotone (invalid below,
// valid above). A bracket (largest known invalid lo, smallest known valid hi)
// shrinks to hi - lo = 1. The first probes are a predicted pair (g, g-1);
// without a prediction the bracket starts at the home floor (one collision
// check per probe: home-invalid is invalid). Then galloping (doubling steps)
// away from the known side while the other is open, then bisection.
//   track({K, guess, floor, valid, nonmonotone}) -> {k (null: none valid), probes}
//   homeFloor(K, homeValid) -> largest home-invalid index below the home
//       threshold (bisection; -1 if index 0 is home-valid)
export async function homeFloor(K, homeValid) {
  let lo = -1, hi = K;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (await homeValid(mid)) hi = mid; else lo = mid;
  }
  return lo;
}

export async function track({ K, guess = null, floor, valid, nonmonotone = () => {} }) {
  const br = { lo: -1, hi: K };
  let up = 1, down = 1, probes = 0;
  if (guess === null) br.lo = await floor();
  while (br.hi - br.lo > 1) {
    let ks;
    if (guess !== null && guess > br.lo && guess < br.hi) ks = guess - 1 > br.lo ? [guess, guess - 1] : [guess];
    else if (br.hi === K) { ks = [Math.min(br.lo + up, K - 1)]; up *= 2; }
    else if (br.lo === -1) { ks = [Math.max(br.hi - down, 0)]; down *= 2; }
    else ks = [(br.lo + br.hi) >> 1];
    guess = null;
    const ok = await Promise.all(ks.map(valid));
    probes += ks.length;
    ks.forEach((k, n) => {
      if (ok[n]) br.hi = Math.min(br.hi, k); else br.lo = Math.max(br.lo, k);
    });
    if (br.lo >= br.hi) {
      nonmonotone(br.hi, br.lo);
      br.lo = br.hi - 1; // the smallest valid probe stands; a lower valid one may exist
    }
  }
  return { k: br.hi === K ? null : br.hi, probes };
}
