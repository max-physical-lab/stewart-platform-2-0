// The ✕ chips of the loads that stay (web/control/disturb/pins.js) on happy-dom: a chip names what it ends ("End …", its
// aria-label, the words the chip shows after the ✕), and pressing it sends the undisturb with the load's id.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows(); // the page's rows: its commands are built from them

install();
// the layer and the canvas are laid out by the page: a fixed box stands for both
Object.getPrototypeOf(document.createElement('div')).getBoundingClientRect ??= () => ({ left: 0, top: 0, width: 100, height: 100 });
globalThis.window ??= { addEventListener() {}, removeEventListener() {} }; // pins.js listens for resize
const { makePins } = await import('../web/control/disturb/pins.js');

class Vec { x = 0; y = 0; z = 0; copy() { return this; } project() { return this; } }
function pins(sent = []) {
  const host = document.createElement('div');
  const canvas = { parentElement: host, getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 100 }) };
  const v = { THREE: { Vector3: Vec }, renderer: { domElement: canvas }, camera: {} };
  const at = () => new Vec();
  return { p: makePins(v, { anchor: at, onTop: at }, (m) => sent.push(m), null), host };
}

test('a load that stays gets a ✕ chip named End …: its aria-label, and its text starts with the ✕', () => {
  const { p, host } = pins();
  p.frame({ events: [{ live: true, kind: 'weight', id: 7, t0: 1, say: 'a weight of 0.2 kg', label: 'weight' }] }, null);
  const chip = host.querySelectorAll('button')[0];
  assert.ok(chip, 'a chip is built');
  assert.equal(chip.getAttribute('aria-label'), 'End a weight of 0.2 kg');
  assert.equal(chip.textContent, '✕ a weight of 0.2 kg');
});

test('pressing the chip sends the undisturb of its load', () => {
  const sent = [];
  const { p, host } = pins(sent);
  p.frame({ events: [{ live: true, kind: 'weight', id: 7, t0: 1, say: 'a weight', label: 'weight' }] }, null);
  host.querySelectorAll('button')[0].dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), [{ type: 'sim', action: 'undisturb', id: 7 }]);
});
