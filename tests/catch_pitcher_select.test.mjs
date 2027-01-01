// The Pitcher card's selects (web/control/catch/pitcher.js configure and the frame guard): a ball kind or an envelope the select does
// not list is none (null), never a throw, and the mini view shows the same. The kit's select throws on a value it does not list.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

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

// writes to one property of a node: the accessor is wrapped, so every set is logged (a rewrite of the same value is still a write)
function writesOf(node, prop) {
  let p = Object.getPrototypeOf(node); // the accessor is on the prototype that declares it (textContent: Node)
  while (!Object.getOwnPropertyDescriptor(p, prop)) p = Object.getPrototypeOf(p);
  const d = Object.getOwnPropertyDescriptor(p, prop);
  const log = [];
  Object.defineProperty(node, prop, { configurable: true, get: () => d.get.call(node), set(v) { log.push(v); d.set.call(node, v); } });
  return log;
}

test('repeated frames with the same unlisted kind write neither the select nor the mini view again', () => {
  const { c, mini, kindSel } = card();
  c.configure(world());
  const selWrites = writesOf(kindSel, 'selectedIndex');
  const miniWrites = writesOf(mini, 'textContent');
  c.frame({ sim: { kind: 'cricket' } });
  assert.equal(kindSel.value, '');
  assert.equal(mini.textContent, '');
  const before = [selWrites.length, miniWrites.length];
  assert.ok(before[0] > 0 && before[1] > 0, 'the first unlisted frame does clear both');
  c.frame({ sim: { kind: 'cricket' } });
  c.frame({ sim: { kind: 'cricket' } });
  assert.deepEqual([selWrites.length, miniWrites.length], before, 'the same kind again is not written');
});

test('a user pick is the shown kind: a frame that names the host kind again puts it back, once', () => {
  const { c, kindSel } = card();
  c.configure(world()); // shows pingpong
  kindSel.value = 'ball';
  kindSel.dispatchEvent(new Event('change')); // the user picks ball
  c.frame({ sim: { kind: 'pingpong' } });
  assert.equal(kindSel.value, 'pingpong', 'the frame is shown: the pick is not kept against the host');
});
