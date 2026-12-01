// The Disturb card's advanced fields (web/control/disturb/card.js render): a field starts at the preset's own value, even outside
// the field's range (the host applies that value, so the screen must show it), and an edit sends only the fields the user changed.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { disturbCard } = await import('../web/control/disturb/card.js');

const PRESET = { shape: 'push', on: 'force', at: [0, 0, 0], dir: [1, 0, 0], rise: -0.5, hold: 3 }; // rise's range is 0..2

test('a field starts at the preset\'s value, outside its range too: the screen shows what the host applies', () => {
  let cfg = null;
  const sent = [];
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, (m) => sent.push(m));
  card.configure({ kinds: { push: PRESET }, limits: { push: { force: 10 } }, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  card.show('push', 100);
  const box = cfg.body.flatMap((n) => [n, ...n.all()]).find((n) => n.attrs?.['aria-label'] === 'rise value');
  assert.ok(box, 'the rise field is on the card');
  assert.equal(box.value, String(PRESET.rise), 'the field shows the preset\'s rise, below its range');
});

test('Apply sends the preset as the card shows it, and an edit sends only the field the user changed', () => {
  let cfg = null;
  const sent = [];
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, (m) => sent.push(m));
  card.configure({ kinds: { push: PRESET }, limits: { push: { force: 10 } }, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  card.show('push', 100);
  const nodes = cfg.body.flatMap((n) => [n, ...n.all()]);
  const apply = nodes.find((n) => n.tagName === 'BUTTON' && n.textContent === 'Apply');
  apply.dispatch('click');
  assert.deepEqual(sent.at(-1), { type: 'sim', action: 'disturb', kind: 'push', size: 10 }, 'no field edit: no field is sent (size is the cap)');
  const hold = nodes.find((n) => n.attrs?.['aria-label'] === 'hold value');
  hold.value = '4';
  hold.dispatch('input');
  apply.dispatch('click');
  assert.deepEqual(sent.at(-1), { type: 'sim', action: 'disturb', kind: 'push', size: 10, hold: 4 });
});
