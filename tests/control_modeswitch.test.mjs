// The mode switch (web/control/modeswitch.js, at the top of Pose control): the host's groups (Hold | Streaming | Position | Auto,
// host/contract/modereg.py), a locked pill says why and gets its own title back when unlocked, a retitle while locked keeps the reason,
// and Pose control (posecontrol.js) shows one template a mode: six axes for Stream and Move, the menu for Script, Auto's words.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const { modeSwitch } = await import('../web/control/modeswitch.js');
const { poseControl } = await import('../web/control/posecontrol.js');
const { reasonSlot } = await import('hwc/control/notice/index.js');
const { setPlainWords } = await import('hwc/control/plain.js');
const { PLAIN_WORDS } = await import('../web/control/plan.js');
setPlainWords(PLAIN_WORDS); // this machine's refusal and need words (plan.js), as the page sets them

const MODES = [['idle', 'Idle', 'the host holds where it is', 'Hold'], ['stream', 'Stream', 'sliders streamed live', 'Streaming'],
  ['move', 'Move', 'set a target, then Go', 'Position'], ['script', 'Script', 'a scripted trajectory', 'Position'],
  ['balance', 'Balance', 'the host keeps a ball on the plate', 'Auto']];
const titleOf = (n) => n.title || n.getAttribute('title');

test('the host\'s groups, in its order: Position holds Move and Script', () => {
  const sw = modeSwitch({ modes: MODES, onMode: () => {} });
  const caps = sw.root.querySelectorAll('span').filter((n) => n.className === 'cap').map((n) => n.textContent);
  assert.deepEqual(caps, ['Hold', 'Streaming', 'Position', 'Auto']);
  assert.ok(sw.root.classList.contains('modesw'), 'the row carries the modesw class (console.css sizes it)');
});

test('no modes: an empty row with the same API, and nothing to press', () => {
  const sw = modeSwitch({ modes: [], onMode: () => assert.fail('no mode to press') });
  assert.equal(sw.root.className, 'segs modesw');
  assert.equal(sw.root.children.length, 0);
  sw.show('idle'); sw.lock('Power is off'); sw.retitle('idle', 'x');
});

test('a locked pill says why; unlocked, its own title back; a retitle while locked keeps the reason', () => {
  let asked = null;
  const sw = modeSwitch({ modes: MODES, onMode: (m) => { asked = m; } });
  const pill = (id) => sw.root.querySelectorAll('button').find((b) => b.getAttribute('data-mode') === id);
  assert.equal(titleOf(pill('balance')), 'auto: the host keeps a ball on the plate');
  sw.lock((id) => (id === 'balance' ? 'no camera' : null));
  assert.equal(pill('balance').getAttribute('aria-disabled') === 'true', true);
  assert.equal(pill('balance').title, 'no camera');
  assert.equal(pill('move').getAttribute('aria-disabled') === 'true', false);
  sw.lock('Power is off');
  sw.retitle('stream', 'streaming: sliders streamed live (50 Hz)');
  assert.equal(pill('stream').title, 'Power is off');
  sw.lock(null);
  assert.equal(pill('stream').title, 'streaming: sliders streamed live (50 Hz)');
  pill('move').dispatchEvent(new Event('click'));
  assert.equal(asked, 'move');
});

test('Pose control shows one template a mode', () => {
  const desk = { add: (o) => { const root = document.createElement('section'); root.append(...o.body); return { root }; } };
  const sw = modeSwitch({ modes: MODES, onMode: () => {} });
  const pose = { root: document.createElement('section'), end: [document.createElement('span')] };
  const script = { root: document.createElement('section'), mini: document.createElement('span') };
  const pc = poseControl(desk, { sw, pose, script, slot: reasonSlot() });
  pc.hello([{ name: 'balance', summary: 'the host keeps a ball on the plate' }]);
  const shown = () => [pose.root.hidden, script.root.hidden];
  pc.select('stream'); assert.deepEqual(shown(), [false, true]);
  pc.select('move'); assert.deepEqual(shown(), [false, true]);
  pc.select('script'); assert.deepEqual(shown(), [true, false]);
  pc.select('balance'); assert.deepEqual(shown(), [true, true]);
  pc.readiness({ modes: { balance: { ok: false, missing: [{ code: 'camera', why: 'camera is none' }] } } });
  assert.match(pc.window.root.textContent, /Camera offline/);
  assert.doesNotMatch(pc.window.root.textContent, /camera is none/, 'the host\'s words stay off the window');
});

// R1: a mode pill locked by readiness says why on Pose control (rank 4, the lowest lane): the first pill in the host's order that is locked.
// Table: five modes x every combination of locks (2^5). A locked pill always has words on the window; none locked, no words.
test('a readiness-locked mode pill has its words on Pose control (rank 4): the first in the host\'s order, for all 5 modes x 32 lock combinations', () => {
  const names = ['hold', 'stream', 'move', 'script', 'balance'];
  const desk = { add: (o) => { const root = document.createElement('section'); root.append(...o.body); return { root }; } };
  for (let mask = 0; mask < 1 << names.length; mask++) {
    const sw = modeSwitch({ modes: [], onMode: () => {} });
    const pose = { root: document.createElement('section'), end: [] };
    const script = { root: document.createElement('section'), mini: document.createElement('span') };
    const slot = reasonSlot();
    const pc = poseControl(desk, { sw, pose, script, slot });
    pc.hello(names.map((n) => ({ name: n, summary: n })));
    const modes = {};
    names.forEach((n, i) => { modes[n] = (mask >> i) & 1 ? { ok: false, missing: [{ code: 'camera', why: `w-${n}` }] } : { ok: true, missing: [] }; });
    pc.readiness({ modes });
    const first = names.find((_, i) => (mask >> i) & 1);
    assert.equal(slot.root.textContent, first ? 'Camera offline' : '', `lock combination ${mask.toString(2).padStart(5, '0')}`);
  }
});
