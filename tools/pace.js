// Questions to the host paced for a drag: at most one every GAP_MS (≤ 30 Hz),
// the latest wins (a pose wanted while one waits replaces it), at most
// MAX_OUT in flight (a slow network queues no more), and an answer older
// than one already handed on, or than a drop(), is dropped. Each answer
// handed on carries its lag: ms from when its question was wanted (the
// latest slider input it answers; inputs it replaced waited longer: a lower
// bound) to its answer. Every question wanted ends in exactly one of
// onAnswer, onError or onDrop (replaced before it was asked, dropped, or its
// answer stale), so a caller waiting on one is always told. Used by the
// ghost's latency study (tools/ghostlat.mjs: several questions in flight; the page
// itself asks one at a time, web/control/target.js). Pure: the question, the clock and the
// timer are injected (tests/pace.test.mjs).
export const GAP_MS = 1000 / 30;
export const MAX_OUT = 4;

// ask(q) -> Promise(answer); onAnswer(answer, q, lagMs); onError(e, q); onDrop(q)
export function makePacer(ask, onAnswer, { now = () => performance.now(), later = setTimeout,
  onError = (..._a) => {}, onDrop = (..._a) => {} } = {}) {
  let want = null, wantAt = 0, sentAt = -Infinity, timer = null, out = 0, seq = 0, shown = 0;

  function pump() {
    if (want === null || timer !== null || out >= MAX_OUT) return;
    const wait = sentAt + GAP_MS - now();
    if (wait > 0) { timer = later(() => { timer = null; pump(); }, wait); return; }
    const q = want, at = wantAt, my = ++seq;
    want = null;
    sentAt = now();
    out++;
    ask(q).then((a) => {
      if (my <= shown) { onDrop(q); return; }
      shown = my;
      try { onAnswer(a, q, now() - at); } catch (e) { onError(e, q); } // onAnswer threw: told; the pump goes on
    }, (e) => { if (my > shown) onError(e, q); else onDrop(q); })
      .finally(() => { out--; pump(); });
  }

  const replace = (q) => { const old = want; want = q; if (old !== null) onDrop(old); };
  return {
    want(q) { replace(q); wantAt = now(); pump(); },
    drop() { replace(null); shown = seq; }, // nothing asked so far is handed on
    busy: () => out > 0 || want !== null,
  };
}
