// The Pitcher card's selects (web/control/catch/pitcher.js configure and the frame guard): a ball kind or an envelope the select does
// not list is none (null), never a throw, and the mini view shows the same. The kit's select throws on a value it does not list.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { pitcherCard } = await import('../web/control/catch/pitcher.js');

const LAUNCH = { range: {}, height: null, distance: null, spin: null };
const world = (o = {}) => ({ balls: ['ball', 'pingpong'], kind: 'pingpong', launch: { ...LAUNCH, envelopes: { drops20: { label: '20 drops' }, drops1: { label: '1 drop' } } },
  hand: { flick: 300, pushS: 1 }, drop: null, ...o });

// a card on a fake desk: the spec it was added with (its mini, kind and pool selects, and the body) and the card's methods
function card() {
  let spec = null;
  const sent = [];
  const c = pitcherCard({ add: (s) => { spec = s; return { root: document.createElement('div') }; } }, (...a) => sent.push(a), 110);
  const mini = spec.end[0];
  const kindSel = spec.end[1].querySelector('select');
  const poolSel = spec.body[0].querySelectorAll('select')[1]; // [preset, pool]
  return { c, mini, kindSel, poolSel, sent };
}

test('a configured kind the world lists is chosen and shown in the mini view', () => {
  const { c, mini, kindSel } = card();
  c.configure(world());
  assert.equal(kindSel.value, 'pingpong');
  assert.equal(mini.textContent, 'pingpong');
});

test('a configured kind the world does not list is none: no throw, the mini view agrees', () => {
  const { c, mini, kindSel } = card();
  assert.doesNotThrow(() => c.configure(world({ kind: 'cricket' })));
  assert.equal(kindSel.value, '');
  assert.equal(mini.textContent, '');
});

test('an envelope the launch table lacks is not chosen; drops20 is when listed', () => {
  const { c, poolSel } = card();
  assert.doesNotThrow(() => c.configure(world({ launch: { ...LAUNCH, envelopes: { drops1: { label: '1 drop' } } } })));
  assert.equal(poolSel.value, '');
  c.configure(world());
  assert.equal(poolSel.value, 'drops20');
});

test('a frame whose kind the world does not list clears the select and the mini view (no throw)', () => {
  const { c, mini, kindSel } = card();
  c.configure(world());
  assert.doesNotThrow(() => c.frame({ sim: { kind: 'cricket' } }));
  assert.equal(kindSel.value, '');
  assert.equal(mini.textContent, '');
  c.frame({ sim: { kind: 'ball' } });
  assert.equal(kindSel.value, 'ball');
  assert.equal(mini.textContent, 'ball');
});
