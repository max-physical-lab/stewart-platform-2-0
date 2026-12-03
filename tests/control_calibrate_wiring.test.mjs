// The Calibrate panel's wiring check (web/control/calibrate/wiring.js): the button sends `cal wiring` (a read: nothing moves, nothing is
// written), and the reply's lines show pass, warn and fail, with the wire of each failure.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { VERB_ROWS } from './control_rows.mjs';
import { setVerbs } from '../web/control/verbmsg.js';
import { cmd } from '../web/control/proto/cmd.js';

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.requestAnimationFrame ??= () => 0;
const { calibratePanel } = await import('../web/control/calibrate/panel.js');

const all = (roots) => roots.flatMap((n) => [n, ...n.querySelectorAll('*')]);

function panel(t) {
  setVerbs(VERB_ROWS);
  let cfg = null;
  const sent = [];
  cmd.setRefusalSink(() => {});
  const p = calibratePanel({ add: (c) => { cfg = c; return { root: document.createElement('section') }; } }, { send: (m) => sent.push(m) });
  t.after(() => { p.active(false); cmd.setRefusalSink(null); });
  return { p, body: () => cfg.body, sent };
}

test('the Check wiring button sends `cal wiring` and nothing else', (t) => {
  const w = panel(t);
  const button = all(w.body()).find((n) => n.getAttribute?.('data-widget') === 'cal-wiring');
  assert.ok(button, 'the button is on the Calibrate card');
  assert.equal(button.getAttribute('data-verb'), 'cal.wiring');
  button.click();
  const sentWiring = w.sent.filter((m) => m.type === 'cal' && m.action === 'wiring');
  assert.equal(sentWiring.length, 1);
  assert.equal(w.sent.filter((m) => m.type === 'calrun').length, 0, 'a read: no calrun (no motion, no write)');
});

test('the reply lists each line as pass, warn or fail, and the failing line names its wire', (t) => {
  const w = panel(t);
  w.p.reply({
    type: 'cal', action: 'wiring',
    data: { ok: false, lines: [
      { name: 'ID 5 (leg 4)', ok: false, warn: false, value: 'silent: no encoder read', expect: 'reads moving', wire: 'FDCAN1 (PD0 rx, PD1 tx, IDs 4–6): its CAN pigtail' },
      { name: 'CONFIG crc', ok: true, warn: false, value: '0x1', expect: '0x1', wire: '' },
      { name: 'rest pose vs landing', ok: true, warn: true, value: 'not checked', expect: 'the landing', wire: '' },
    ] },
  });
  const text = all(w.body()).map((n) => n.textContent).join('\n');
  assert.ok(text.includes('1 of 3 lines fail'));
  assert.ok(text.includes('FAIL  ID 5 (leg 4)'));
  assert.ok(text.includes('check: FDCAN1 (PD0 rx, PD1 tx, IDs 4–6): its CAN pigtail'));
  assert.ok(text.includes('warn  rest pose vs landing'));
  assert.ok(text.includes('pass  CONFIG crc'));
});
