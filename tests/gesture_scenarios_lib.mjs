// The 88 scripted presses of web/control/disturb/gesture.js (4 kinds x Shift or not x 11 scripts): runScenarios(attachGesture)
// returns, per press, every command it sent and every HUD and UI call it made, in order. The golden
// (disturb_gesture_scenarios.golden.json) is recorded from the gesture before its split, so a split must not move it.

const ev = (x, y, shiftKey = false) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey });
const noop = () => {};

function rig(attachGesture, { kind = 'hit', pct = 100, sendOk = () => true } = {}) {
  const sent = [], log = [];
  let claimed = null, gesture = null;
  const router = { add(spec) { claimed = spec; }, remove: noop, tool: () => 'disturb', use: noop };
  const P0 = { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] };
  const xy = [0, 0];
  const picker = { pick: () => ({ key: 'plate', P: P0, xy }), flat: (e) => ({ x: e.clientX, y: e.clientY, z: 0, toArray: () => [e.clientX, e.clientY, 0] }),
    plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => ({ negate: () => ({ toArray: () => [0, 0, -1] }), toArray: () => [0, 0, 1] }) };
  const state = { pct, kind, lift: false, dir: 0, twist: 1 };
  const caps = () => ({ stream: { force: 10, torque: 1, ball: 10, base: 1 }, hit: { force: 10, torque: 1, ball: 10, base: 1 } });
  const hud = { ring: noop, arrow: noop, twist: noop, ripple: noop, hover: noop,
    say: (t, tone, f) => log.push(['say', t, tone ?? null, f ?? null]), clearSay: () => log.push(['clearSay']),
    result: (t, tone) => log.push(['result', t, tone ?? null]) };
  gesture = attachGesture({}, loads, hud, picker, router, {
    send: (m) => { sent.push(JSON.parse(JSON.stringify(m))); log.push(['send']); return sendOk(m); },
    enabled: () => true, caps, state: () => state, set: noop, windS: () => 2, ui: (s) => log.push(['ui', s?.phase ?? null]),
    failed: (msg) => { log.push(['fail', msg?.action ?? null]); gesture.cancel(); } });
  return { sent, log, hand: () => claimed, gesture: () => gesture };
}

const SCRIPTS = ['tap', 'drag', 'dragshift', 'cancel', 'cancelAfterDrag', 'dispose', 'linkdown', 'dragPastCap', 'dragAfterCancel', 'tapZeroCap', 'pct0'];

export function runScenarios(attachGesture) {
  const out = {};
  let t = 1000;
  const realNow = performance.now;
  performance.now = () => t; // the clock is frozen: every press is timed by the script, not by the wall
  try {
    for (const kind of ['hit', 'hold', 'sine', 'wind']) {
      for (const shift of [false, true]) {
        for (const scen of SCRIPTS) {
          t = 1000;
          const linkdown = scen === 'linkdown';
          const r = rig(attachGesture, { kind, pct: scen === 'pct0' ? 0 : 100, sendOk: linkdown ? (m) => m.action !== 'disturb' && m.action !== 'stream' : () => true });
          const key = [kind, shift, scen].join('/');
          try {
            const h = r.hand().claim(ev(0, 0));
            if (!h) { out[key] = 'noclaim'; continue; }
            if (scen === 'tap' || scen === 'pct0') { t += 400; h.up(ev(0, 0, shift)); }
            else if (scen === 'drag' || scen === 'dragshift') { h.move(ev(50, 0)); t += 300; h.move(ev(80, 10)); h.up(ev(80, 10, scen === 'dragshift' || shift)); }
            else if (scen === 'dragPastCap') { h.move(ev(200, 0)); h.up(ev(200, 0, shift)); }
            else if (scen === 'cancel') { t += 200; h.cancel(); }
            else if (scen === 'cancelAfterDrag') { h.move(ev(50, 0)); h.move(ev(70, 0)); h.cancel(); }
            else if (scen === 'linkdown') { h.move(ev(50, 0)); h.move(ev(90, 0)); h.up(ev(90, 0, shift)); }
            else if (scen === 'dispose') { h.move(ev(50, 0)); r.gesture().dispose(); }
            else if (scen === 'tapZeroCap') { h.up(ev(0, 0, shift)); }
            else if (scen === 'dragAfterCancel') { h.move(ev(50, 0)); h.cancel(); h.up(ev(50, 0, shift)); }
            out[key] = { sent: r.sent, log: r.log };
          } catch (e) { out[key] = 'THREW ' + e.message; }
        }
      }
    }
  } finally { performance.now = realNow; }
  return out;
}
