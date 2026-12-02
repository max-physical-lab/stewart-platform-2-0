// Test doubles the control tests share: a clock the test moves by hand, a WebSocket stand-in (the socket registry is the module's),
// and the two desks the page's windows are built on (the card-skeleton desk records each add; the workspace desk records what is shown).
// A clock fires a timer when the clock passes its time; a socket records what it is sent (JSON) and what it was given (say).

export function fakeClock() {
  let t = 0;
  const timers = [];
  return {
    now: () => t,
    after: (ms, fn) => { const x = { at: t + ms, fn, live: true }; timers.push(x); return () => { x.live = false; }; },
    advance(ms) { t += ms; for (const x of timers) if (x.live && x.at <= t) { x.live = false; x.fn(); } },
  };
}

// every socket a test opens, in order (sockets.at(-1) is the latest)
export const sockets = [];
export class FakeSocket {
  constructor(url) { this.url = url; this.readyState = 0; this.closed = false; this.sent = []; sockets.push(this); }
  open() { this.readyState = 1; this.onopen?.(); }
  say(m) { this.onmessage?.({ data: JSON.stringify(m) }); }
  close() { this.closed = true; this.readyState = 2; }
  send(m) { this.sent.push(parsed(m)); }
}
const parsed = (m) => { try { return JSON.parse(m); } catch { return m; } }; // a send that is not JSON is kept as given

// the card-skeleton desk: each add is recorded in adds; its root holds the head, body and end nodes
export function fakeDesk() {
  const adds = [];
  return { adds, add(o) {
    adds.push(o);
    const root = document.createElement('section');
    root.append(...(o.head ?? []), ...(o.body ?? []), ...(o.end ?? []));
    return { root, show() {}, add() {} };
  } };
}

// the workspace desk: shown maps each window id to whether it is on
export function shownDesk() {
  const shown = new Map();
  const desk = { add: (o) => { const w = { root: {}, body: o.body, show: (on) => { shown.set(o.id, on); } }; shown.set(o.id, true); return w; },
    reset() {}, ready() {} };
  return { desk, shown };
}
