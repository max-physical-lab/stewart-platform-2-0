// The Pitcher card on the kit (web/control/catch/pitcher.js): its commands are locked for the lack of a world or by the gate
// (lock.js: the reason is the title; the control's own title comes back on unlock), its flick and push titles are retitled from
// the host's hand, and a launch range is a kit slider whose scale is the range's (log or linear) and whose text is its unit.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { pitcherCard } = await import('../web/control/catch/pitcher.js');

const LAUNCH = { range: {}, height: null, distance: null, spin: null };
const world = (o = {}) => ({ balls: ['ball', 'pingpong'], kind: 'pingpong', launch: { ...LAUNCH, envelopes: { drops20: { label: '20 drops' } } },
  hand: { flick: 300, pushS: 1 }, drop: null, ...o });

// a card on a fake desk: its body (the window's controls) and the card's methods
function card() {
  let spec = null;
  const c = pitcherCard({ add: (s) => { spec = s; return { root: document.createElement('div') }; } }, () => {}, 110);
  const buttons = spec.body.flatMap((n) => n.querySelectorAll('button'));
  const named = (text) => buttons.find((b) => b.textContent === text);
  const ranges = (sel) => spec.body.flatMap((n) => n.querySelectorAll('input')).filter((i) => i.attrs.type === 'range' && sel(i));
  return { c, spec, named, buttons, ranges };
}
const locked = (b) => b.getAttribute('aria-disabled') === 'true';

test('without a world the commands are locked; a configured world unlocks them, each keeping its own title', () => {
  const { c, named } = card();
  c.configure(null); // a hub with no simulated world: the commands wait for one (paint runs at configure)
  assert.ok(locked(named('Throw')), 'no world: Throw is locked');
  assert.equal(named('Throw').getAttribute('title'), null, 'the lock keeps the own title (none)');
  c.configure(world());
  assert.ok(!locked(named('Throw')), 'a world: Throw is on');
});

test('the gate locks the commands with its reason as the title, and unlocking brings the own title back', () => {
  const { c, named } = card();
  c.configure(world());
  c.lock('Resume to throw');
  assert.ok(locked(named('Throw')));
  assert.equal(named('Throw').getAttribute('title'), 'Resume to throw');
  assert.ok(locked(named('Flick')));
  c.lock(null);
  assert.ok(!locked(named('Throw')));
  assert.equal(named('Throw').getAttribute('title'), null);
});

test('the flick and push titles come from the host\'s hand, and survive a lock', () => {
  const { c, named } = card();
  c.configure(world());
  assert.equal(named('Flick').getAttribute('title'), 'kick the ball sideways (300 mm/s)');
  c.lock('Resume to throw');
  assert.equal(named('Flick').getAttribute('title'), 'Resume to throw');
  c.lock(null);
  assert.equal(named('Flick').getAttribute('title'), 'kick the ball sideways (300 mm/s)');
  assert.equal(named('Push').getAttribute('title'), 'a steady push on the ball for 1 s');
});

test('a log range is the kit slider\'s scale: the middle of the track reads the geometric middle, with the range\'s unit', () => {
  const { c, spec } = card();
  const height = { lo: 1, hi: 100, log: true, unit: 'mm', fix: 0 };
  c.configure(world({ launch: { ...LAUNCH, height, envelopes: { drops20: { label: '20 drops' } } } }));
  const range = spec.body.flatMap((n) => n.querySelectorAll('input')).find((i) => i.attrs.type === 'range' && i.attrs.max === '1000');
  assert.ok(range, 'a range input is built for the height row');
  range.value = '500';
  range.dispatch('input');
  const out = spec.body.flatMap((n) => n.querySelectorAll('output')).find((o) => o.textContent.endsWith('mm'));
  assert.ok(out, 'the height row shows its value with the unit');
  assert.equal(out.textContent, '10 mm');
});

test('the launch rows of the host\'s table are kit sliders: they build, read their unit and lock with the world', () => {
  const { c, spec } = card();
  const range = { speed: { lo: 0.5, hi: 10, log: true, unit: 'm/s', fix: 1 } };
  c.configure(world({ launch: { ...LAUNCH, range, envelopes: { drops20: { label: '20 drops' } } } }));
  const outs = spec.body.flatMap((n) => n.querySelectorAll('output'));
  assert.ok(outs.some((o) => /^\d+\.\d m\/s$/.test(o.textContent)), `a speed row reads m/s, got ${outs.map((o) => o.textContent)}`);
  const ranges = () => spec.body.flatMap((n) => n.querySelectorAll('input')).filter((i) => i.attrs.type === 'range');
  assert.ok(ranges().every((s) => !s.disabled), 'a world: the sliders are on');
  c.configure(null); // rebuilds the launch rows; the aim rows stay, and every row is locked
  assert.ok(ranges().length > 0 && ranges().every((s) => s.disabled), 'no world: the sliders are locked (natively disabled, as an input is)');
});
