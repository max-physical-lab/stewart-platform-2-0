// The hand gestures' arithmetic, no DOM (tests/disturb_gesture.test.mjs): a press that drags is a push whose
// force follows the drag's length, a press that stays is a hit whose impulse follows how long it was held, and the
// commands both send (host/primitive.py). The caps are the host's (hello.sim.disturb.gesture), kept under the
// stability battery's verified margins; the page only turns a hand into numbers.

export const PULL_MM = 150; // mm of drag for the full push
export const CHARGE_S = 1.2; // s held for the full hit
export const MOVE_PX = 6; // px of travel that makes a press a drag
export const MIN_PULL = 4; // mm: a drag shorter than this has no direction
export const SEND_MS = 33; // the push is streamed at most this often
export const BEAT_MS = 200; // ...and repeated this often while the hand rests (the host's TTL is 1 s)

// {dir, force, length}: the push from the press P to the pointer Q (world mm), along the horizontal part of the drag,
// force = cap·length/PULL_MM (linear, held to cap); null while it is too short to mean it.
export function pushOf(P, Q, cap) {
  const dx = Q[0] - P[0], dy = Q[1] - P[1], L = Math.hypot(dx, dy);
  if (!(L >= MIN_PULL)) return null;
  const length = Math.min(L, PULL_MM);
  return { dir: [dx / L, dy / L, 0], force: +(cap * length / PULL_MM).toPrecision(3), length };
}

// how full the hit's charge is after `ms` held: 0..1 (a light tap at once, the cap after CHARGE_S)
export const charge = (ms) => Math.min(1, Math.max(0, ms / 1000 / CHARGE_S));

// the impulse of a hit held `ms`: cap·charge², so the light end is fine to reach; never less than a hundredth of the cap
export const impulseOf = (ms, cap) => +(cap * Math.max(0.01, charge(ms) ** 2)).toPrecision(3);

export const hitMsg = (xy, dir, J) => ({ type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'impulse',
  size: J, point: xy.map((x) => Math.round(x * 10) / 10), dir: dir.map((x) => +x.toFixed(4)) });
export const pushMsg = (xy) => ({ type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'stream',
  point: xy.map((x) => Math.round(x * 10) / 10), dir: [1, 0, 0] });
export const streamMsg = (vec) => ({ type: 'sim', action: 'stream', vec: vec.map((x) => +x.toFixed(4)) });
export const endMsg = () => ({ type: 'sim', action: 'stream', end: true });

// what the cursor over a grabbable thing says (phase b: the plate)
export const HINTS = {
  plate: { icon: '✋', text: 'click: hit · drag: push' },
};

// the words for a gesture in progress (the host's `say` follows once it exists: host/primitive.py phrase)
export const sayPush = (force) => `≈ Drag ${force} N`;
export const sayHit = (J) => `≈ Tap ${J} N·s`;

// a command as the user pastes it: the event's cmd under the sim disturb envelope
export const copyText = (cmd) => JSON.stringify({ type: 'sim', action: 'disturb', ...cmd });

// the charge ring's sweep (rad) and whether it is at the cap
export const ring = (ms) => ({ sweep: 2 * Math.PI * charge(ms), full: charge(ms) >= 1 });
