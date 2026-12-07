// A hand on the Disturb tool without the 3D view (web/control/disturb/gesture.js): the router, the picker, the HUD and the ctx are
// stubs that record. `action`: drag | rotate | hit (the dock's); `key`: what is under the pointer (plate | ball); `xy`: the press's
// point on the plate (mm); capFor(): the plate drag's cap (may change between moves); sendOk(msg): the link's answer (true sent, false
// down). The plate's xy is the event's own (clientX, clientY), so a rotate's angle is the pointer's. Returns the sent messages, the
// refusals the card was told (`failed` cancels the press unless cancelOnFail is false, as web/control/disturb/view.js does), the log of
// what the page drew and sent in order, the HUD's line and the router's owner.
export const ev = (x, y) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey: false });
const noop = () => {};

export function rig(attachGesture, { action = 'hit', key = 'plate', xy = [0, 0], capFor = () => 10, pct = 100, sendOk = () => true, cancelOnFail = true } = {}) {
  const sent = [], failures = [], log = [], screen = { line: null }, tools = [];
  let claimed = null, gesture = null;
  const router = { add(spec) { claimed = spec; }, remove: noop, tool: () => 'disturb', use: (t) => tools.push(t) };
  const P0 = { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] };
  const pick = (e, balls = true) => (key === 'ball' && balls ? { key, P: P0, dir: [1, 0, 0] } : { key: 'plate', P: P0, xy });
  const picker = { pick, flat: (e) => ({ x: e.clientX, y: e.clientY, z: 0, toArray: () => [e.clientX, e.clientY, 0] }),
    plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => ({ negate: () => ({ toArray: () => [0, 0, -1] }), toArray: () => [0, 0, 1] }) }; // the press pushes down: the normal's opposite
  const state = { pct, action };
  const caps = () => ({ stream: { force: capFor(), torque: 1, ball: 10 }, hit: { force: 10, ball: 10 } });
  const hud = { ring: noop, arrow: noop, twist: noop, hover: noop,
    say: (t, tone, f) => { screen.line = t; log.push(['say', t, tone ?? null, f ?? null]); },
    clearSay: () => { screen.line = null; log.push(['clearSay']); } };
  gesture = attachGesture(loads, hud, picker, router, {
    send: (m) => { sent.push(JSON.parse(JSON.stringify(m))); log.push(['send']); return sendOk(m); },
    enabled: () => true, caps, state: () => state, set: noop, ui: (s) => log.push(['ui', s?.phase ?? null]),
    failed: (msg) => { failures.push(msg); log.push(['fail']); screen.line = msg; if (cancelOnFail) gesture.cancel(); } });
  return { sent, failures, log, screen, tools, hand: () => claimed, gesture: () => gesture };
}
