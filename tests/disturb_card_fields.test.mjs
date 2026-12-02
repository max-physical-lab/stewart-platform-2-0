// The Disturb card's advanced fields (web/control/disturb/card.js render): a field starts at the preset's own value, even outside
// the field's range (the host applies that value, so the screen must show it), and an edit sends only the fields the user changed.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

install();
const { disturbCard } = await import('../web/control/disturb/card.js');

const PRESET = { shape: 'push', on: 'force', at: [0, 0, 0], dir: [1, 0, 0], rise: -0.5, hold: 3 }; // rise's range is 0..2

test('a field starts at the preset\'s value, outside its range too: the screen shows what the host applies', () => {
  let cfg = null;
  const sent = [];
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, (m) => sent.push(m));
  card.configure({ kinds: { push: PRESET }, limits: { push: { force: 10 } }, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  card.show('push', 100);
  const box = cfg.body.flatMap((n) => [n, ...n.querySelectorAll("*")]).find((n) => n.getAttribute?.('aria-label') === 'rise value');
  assert.ok(box, 'the rise field is on the card');
  assert.equal(box.value, String(PRESET.rise), 'the field shows the preset\'s rise, below its range');
});

test('Apply sends the preset as the card shows it, and an edit sends only the field the user changed', () => {
  let cfg = null;
  const sent = [];
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, (m) => sent.push(m));
  card.configure({ kinds: { push: PRESET }, limits: { push: { force: 10 } }, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  card.show('push', 100);
  const nodes = cfg.body.flatMap((n) => [n, ...n.querySelectorAll("*")]);
  const apply = nodes.find((n) => n.tagName === 'BUTTON' && n.textContent === 'Apply');
  apply.dispatchEvent(new Event('click'));
  assert.deepEqual(sent.at(-1), { type: 'sim', action: 'disturb', kind: 'push', size: 10 }, 'no field edit: no field is sent (size is the cap)');
  const hold = nodes.find((n) => n.getAttribute?.('aria-label') === 'hold value');
  hold.value = '4';
  hold.dispatchEvent(new Event('input'));
  apply.dispatchEvent(new Event('click'));
  assert.deepEqual(sent.at(-1), { type: 'sim', action: 'disturb', kind: 'push', size: 10, hold: 4 });
});

// Copy and End loads on the Disturb card are the kit's buttons: Copy is locked until the host reports a load (its reason is
// the title), End loads is in the head and sends the undisturb
test('Copy is a locked kit button until a load is reported; End loads is a kit button in the head', () => {
  let cfg;
  const sent = [];
  const fakeNode = Object.getPrototypeOf(document.createElement('div'));
  fakeNode.appendChild ??= function appendChild(c) { this.append(c); return c; }; // the card's event list appends rows with appendChild
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, (m) => sent.push(m));
  card.configure({ kinds: { push: PRESET }, limits: { push: { force: 10 } }, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  const all = (roots) => roots.flatMap((n) => [n, ...n.querySelectorAll("*")]);
  const copy = all(cfg.body).find((n) => n.tagName === 'BUTTON' && n.textContent === 'copy as command');
  assert.equal(copy.getAttribute('aria-disabled'), 'true');
  assert.equal(copy.title, 'nothing applied yet');
  assert.notEqual(copy.disabled, true, 'no native disabled');
  const stop = all(cfg.head).find((n) => n.tagName === 'BUTTON' && n.textContent === 'End loads');
  assert.equal(stop.getAttribute('data-verb'), 'sim.undisturb');
  stop.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'sim', action: 'undisturb' }]);
  card.frame({ events: [{ cmd: 'disturb push', say: 'a push', metrics: {}, label: 'push', size: 1, unit: 'N' }], weight: null });
  assert.equal(copy.getAttribute('aria-disabled'), null, 'a load reported: Copy is on');
});
