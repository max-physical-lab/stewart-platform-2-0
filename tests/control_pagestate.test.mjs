// The page's one shared state (web/control/state/pageState.js, Phase 5): a subscriber hears a selector's value when it changes,
// never on a set that leaves it as it was; the named setters write one field each; a selector returning an object is compared by its fields.
import assert from 'node:assert/strict';
import test from 'node:test';
import { createPageState, FIELDS } from '../web/control/state/pageState.js';

test('a subscriber hears its selector only when the value changes (not on an equal set)', () => {
  const s = createPageState({ link: false });
  const seen = [];
  s.subscribe((st) => st.link, (v, prev) => seen.push([v, prev]));
  s.set({ link: false }); // no change
  s.set({ link: true });
  s.set({ link: true }); // again: no change
  s.set({ link: false });
  assert.deepEqual(seen, [[true, false], [false, true]]);
});

test('a selector that returns an object is compared field by field (a fresh equal object is no change)', () => {
  const s = createPageState({ link: true, paused: false });
  let calls = 0;
  s.subscribe((st) => ({ link: st.link, paused: st.paused }), () => { calls++; });
  s.set({ mode: 'stream' }); // not selected: no call
  s.set({ paused: false });
  assert.equal(calls, 0);
  s.set({ paused: true });
  assert.equal(calls, 1);
});

test('session counts the hellos: a subscriber on it hears every session, equal or not', () => {
  const s = createPageState();
  let calls = 0;
  s.subscribe((st) => st.session, () => { calls++; });
  const m = { rows: [] };
  s.setHello({ ...m }); s.setHello({ ...m });
  assert.equal(calls, 2);
});

test('the named setters write one field each and nothing else', () => {
  const s = createPageState({ link: false, ready: null });
  s.setLink(true); s.setPower('stopped'); s.setLease('#4 agent'); s.setPaused(true); s.setMode('move'); s.setReady({ rev: 2 });
  assert.deepEqual(s.get(), { mode: 'move', power: 'stopped', lease: '#4 agent', paused: true, link: true, ready: { rev: 2 }, hello: null, session: 0, playback: null, calibrating: false, held: null });
});

test('fields are the declared set, and the store reads no other', () => {
  assert.deepEqual([...FIELDS], ['mode', 'power', 'lease', 'paused', 'link', 'ready', 'hello', 'session', 'playback', 'calibrating', 'held']);
  assert.deepEqual(Object.keys(createPageState().get()).sort(), [...FIELDS].sort());
});

test('an unsubscribed callback is not called again', () => {
  const s = createPageState({ link: false });
  let n = 0;
  const off = s.subscribe((st) => st.link, () => { n++; });
  s.setLink(true); off(); s.setLink(false);
  assert.equal(n, 1);
});

// the gate's facts (web/control/gate/gate.js gateFacts): the page re-applies its locks when one of them changes, and only then
test('the gate subscriber hears a fact change, a session, and nothing else', async () => {
  const { gateFacts } = await import('../web/control/gate/gate.js');
  const s = createPageState({ link: true, power: 'on' });
  let n = 0;
  s.subscribe(gateFacts, () => { n++; });
  s.setPower('on'); s.setReady(null); // equal values: no call
  assert.equal(n, 0);
  s.setPower('stopped'); assert.equal(n, 1);
  s.setLink(false); assert.equal(n, 2);
  s.setHello({ rows: [] }); assert.equal(n, 3); // a session: the verb rows may differ
  s.setLease('#2 agent'); s.setPaused(true); s.setMode('move'); assert.equal(n, 6);
});
