// Time slicing for the live motion-space work (cursor.js, ranges.js): run
// about BUDGET ms, then give the thread back. A browser clamps nested
// setTimeout(0) to ≥ 4 ms after five levels, so it yields through
// scheduler.yield or a MessageChannel; node through setImmediate.
export const BUDGET = 8; // ms of work per slice

function channel() {
  const queue = [], mc = new MessageChannel();
  mc.port1.onmessage = () => queue.shift()();
  return (f) => { queue.push(f); mc.port2.postMessage(null); };
}

export const nextTick = globalThis.scheduler?.yield ? (f) => globalThis.scheduler.yield().then(f)
  : typeof document !== 'undefined' && typeof MessageChannel !== 'undefined' ? channel()
    : globalThis.setImmediate ? (f) => setImmediate(f) : (f) => setTimeout(f, 0);
