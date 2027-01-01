import { policy } from 'hwc/control/policy.js';
// The control page's playout buffer: the host's frames drawn at the pace the
// host sent them (FRAME apart), not the network's. Over WiFi to felix the
// frames arrive in bursts (ping 19–245 ms: gaps up to 0.8 s, then a burst
// 3 ms apart), so drawn on arrival the machine stutters. Each frame carries
// w, the host's clock when it was sent; a frame is handed on at
// w + base + delay of this page's clock, where base is the least lag
// (arrival − w: the clocks' offset plus the fastest trip) of the last WINDOW s
// and delay the Q quantile of the lags above it, at most policy.playout.maxDelayS (latency
// past it costs more than the smoothness buys). Each moves at once the way
// that keeps frames from being late (base down, delay up) and back at most
// EASE s per s (a spike leaving the window would otherwise jump every frame
// due at once: gaps of 2 frames). On this computer the lags barely spread,
// so the delay is a few ms. A message that is not a frame (a refusal, a plan,
// the walls) is queued in its place by after(fn): it runs once every frame the
// host sent before it has been handed on, never ahead of them. Pure: the clock
// and the hand-on are injected (tests/playout.test.mjs).
const Q = 0.99; // quantile of the lag spread the delay covers (1 % of frames may come late)
const EASE = policy.playout.easeRatePerS; // s per s: how fast base rises and delay falls
const MAX_QUEUE = 120; // frames held at most (2 s): past it, all are handed on

export function makeHandOn(deliver, now) {
  let q = [], lags = [], base = null, delay = 0, last = null; // q: frames, and after()'s {run} among them
  const hand = (x) => (x.run ? x.run() : deliver(x));
  function push(f) {
    if (typeof f.w !== 'number') {
      deliver(f);
      return;
    } // a host without w: as it comes
    const t = now(), ease = last === null ? 0 : EASE * (t - last);
    last = t;
    lags.push([t, t - f.w]);
    while (lags[0][0] < t - policy.playout.windowS)
      lags.shift();
    const ls = lags.map((l) => l[1]).sort((a, b) => a - b);
    base = base === null ? ls[0] : Math.min(ls[0], base + ease);
    const want = Math.min(policy.playout.maxDelayS, Math.max(0, ls[Math.floor(Q * (ls.length - 1))] - base));
    delay = Math.max(want, delay - ease);
    q.push(f);
    if (q.length > MAX_QUEUE)
      flush();
  }
  function tick() { // hand on every frame now due, in order (and the messages queued behind them); true while some are still held
    const t = now();
    while (q.length && (q[0].run || q[0].w + base + delay <= t))
      hand(q.shift());
    return q.length > 0;
  }
  function flush() {
    const was = q;
    q = [];
    for (const x of was)
    hand(x);
  }
  // discards what is held (never handed on) and forgets the host's clock
  function drop() {
    q = [];
    lags = [];
    base = last = null;
    delay = 0;
  }
  // fn once the frames pushed so far are handed on: now, if none is held
  function after(fn) {
    if (q.length)
    q.push({ run: fn }); else
    fn();
  }
  return {
    push, tick, flush, after,
    reset() {
      flush();
      drop();
    }, // a new connection: a new host clock, maybe
    drop, // the line moved to another machine: what the old one sent is not shown on the new
    held: () => q.length,
    delay: () => delay,
  };
}
