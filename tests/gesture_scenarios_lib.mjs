// The 30 scripted presses of web/control/disturb/gesture.js (3 actions x 10 scripts): runScenarios(attachGesture) returns, per press,
// every command it sent and every HUD and UI call it made, in order (the rig: gesture_rig.mjs). The golden
// (disturb_gesture_scenarios.golden.json) pins them: a change in what a press sends or shows moves it, deliberately.
import { ev, rig } from './gesture_rig.mjs';

const SCRIPTS = ['tap', 'drag', 'cancel', 'cancelAfterDrag', 'dispose', 'linkdown', 'dragPastCap', 'dragAfterCancel', 'tapAtOnce', 'pct0'];

export function runScenarios(attachGesture) {
  const out = {};
  let t = 1000;
  const realNow = performance.now;
  performance.now = () => t; // the clock is frozen: every press is timed by the script, not by the wall
  try {
    for (const action of ['drag', 'rotate', 'hit']) {
      for (const scen of SCRIPTS) {
        t = 1000;
        const r = rig(attachGesture, { action, pct: scen === 'pct0' ? 0 : 100, sendOk: scen === 'linkdown' ? (m) => m.action !== 'disturb' && m.action !== 'stream' : () => true });
        // a rotate is read in the pointer's angle about the centre: the same script, the screen's axes swapped
        const at = (x, y) => (action === 'rotate' ? ev(y, x) : ev(x, y));
        const key = [action, scen].join('/');
        try {
          const h = r.hand().claim(ev(0, 0));
          if (!h) { out[key] = 'noclaim'; continue; }
          if (scen === 'tap' || scen === 'pct0') { t += 400; h.up(at(0, 0)); }
          else if (scen === 'drag') { h.move(at(50, 0)); t += 300; h.move(at(80, 10)); h.up(at(80, 10)); }
          else if (scen === 'dragPastCap') { h.move(at(200, 0)); h.up(at(200, 0)); }
          else if (scen === 'cancel') { t += 200; h.cancel(); }
          else if (scen === 'cancelAfterDrag') { h.move(at(50, 0)); h.move(at(70, 0)); h.cancel(); }
          else if (scen === 'linkdown') { h.move(at(50, 0)); h.move(at(90, 0)); h.up(at(90, 0)); }
          else if (scen === 'dispose') { h.move(at(50, 0)); r.gesture().dispose(); }
          else if (scen === 'tapAtOnce') { h.up(at(0, 0)); }
          else if (scen === 'dragAfterCancel') { h.move(at(50, 0)); h.cancel(); h.up(at(50, 0)); }
          out[key] = { sent: r.sent, log: r.log };
        } catch (e) { out[key] = 'THREW ' + e.message; }
      }
    }
  } finally { performance.now = realNow; }
  return out;
}
