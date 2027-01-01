import { WINDOWS } from '../web/control/plan.js';
// A refused Calibrate (power/recovery.js) is said once, by the Machine window's line. The other verbs' count is tested in hw-console.
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, POWER_RIG } from './control_rows.mjs';
import { mustSayOnce } from './control_assertive.mjs';

useVerbRows();
install();
const { powerCard } = await import('hwc/control/power.js');
const { createGate } = await import('hwc/control/gate/gate.js');
const { rowOf } = await import('hwc/control/verbmsg.js');
const { makeRefusals } = await import('hwc/control/refusals.js');
const { plainRefusal } = await import('hwc/control/plain.js');

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root, show() {}, body: root }; } };

// the Machine window routed as the page routes it (refusals.js over the registry's owners); `sendOk`: what the link answers
function rig(sendOk = true) {
  const sent = [];
  const gate = createGate(() => ({ up: true, paused: false, off: true, state: 'off', lead: null, readiness: null, row: rowOf }));
  const power = powerCard(desk, (m) => { sent.push(m); return sendOk; }, { ...POWER_RIG, clock: () => 0, later: () => 0, gate });
  power.frame({ host: { power: { state: 'off', drives: ['off', 'off'], fault: null } }, power_can: { enable: null, release: null, stop: null, clear: 'not_clearable' } });
  const now = document.createElement('p');
  now.setAttribute('role', 'alert');
  const refusals = makeRefusals({ registry: WINDOWS, windows: new Map([['power', { refused: (t) => power.failed(t) }]]),
    fallback: (t) => { now.textContent = t; }, mode: () => 'idle' });
  const press = () => [...power.root.querySelectorAll('button')].find((b) => b.textContent === 'Calibrate').dispatchEvent(new Event('click'));
  const hostRefuses = (message) => {
    const m = sent.at(-1);
    refusals.refused(plainRefusal({ re: m.type, action: m.action, widget: rowOf(m.type, m.action)?.widget, message, ask: m.ask }));
  };
  return { press, hostRefuses, roots: [power.root, now] };
}

test('Calibrate: not sent (link down) is said once', () => {
  const r = rig(false);
  r.press();
  mustSayOnce('Calibrate not sent', r.roots);
});

test('Calibrate: a host refusal is said once', () => {
  const r = rig();
  r.press();
  r.hostRefuses('refused by the host');
  mustSayOnce('Calibrate refused', r.roots, 'Couldn\'t calibrate');
});
