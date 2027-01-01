// The machine pill (web/control/machinepill.js): kind from hello, the link from frame.machine (host/served/realframe.py machine).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const { pill } = await import('../web/control/machinepill.js');
const at = (link, why = null) => ({ machine: { kind: 'real', link, why, device: '/dev/cu.x' } });

test('the pill says the kind and, off the sim, the link', () => {
  assert.deepEqual(pill({ kind: 'sim' }, { machine: null }), { text: 'SIM', tone: 'cool' });
  assert.equal(pill({ kind: 'emu' }, { machine: { kind: 'emu', link: 'connected' } }).text, 'EMU · connected');
  assert.equal(pill({ kind: 'real' }, at('connected')).text, 'REAL · connected');
  assert.equal(pill({ kind: 'real' }, at('link_down', 'no status for 300 ms')).text, 'REAL · disconnected', 'the host\'s reason is not printed: the plain word');
  assert.equal(pill({ kind: 'real' }, at('no_device')).text, 'REAL · not plugged in');
  assert.deepEqual(pill({ kind: 'real' }, null), { text: 'REAL', tone: 'alarm' });
});
