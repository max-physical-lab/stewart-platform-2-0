// The notice module (web/control/notice/index.js, Phase 3c): the five forms of feedback on happy-dom. A refusal is role=alert and holds
// against a generic line; a transient message is role-set at its level and clears after its time (onEnd only on the timer); the
// reason line is one line that says why a control waits. The kit's progress row is a live region (role=status).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const { inlineNote, liveNode, notice, progress, reasonLine, stateWord, FORMS, LEVEL_ROLE } = await import('../web/control/notice/index.js');

test('the five legal forms, and the two roles a level may take', () => {
  assert.deepEqual(FORMS, ['note', 'progress', 'state', 'notice', 'reason']);
  assert.deepEqual(LEVEL_ROLE, { polite: 'status', assertive: 'alert' });
});

test('a card note: a result carries no role; a refusal (tone bad) is role=alert; a generic line takes the role back', () => {
  const n = inlineNote(1);
  n.set('saved', 'ok');
  assert.equal(n.root.getAttribute('role'), null, 'a result is not announced');
  n.set('the host refused: out of reach', 'bad');
  assert.equal(n.root.getAttribute('role'), 'alert');
  assert.equal(n.root.textContent, 'the host refused: out of reach');
  n.set('moving: 40 %', 'warn');
  assert.equal(n.root.getAttribute('role'), null, 'the next result takes the role back');
  n.clear();
  assert.equal(n.root.textContent, '', 'clear empties the line');
});

test('a note refuses an unknown tone, naming the fix (the refuse path is gone: a refusal is set(text, bad))', () => {
  const n = inlineNote(1);
  assert.throws(() => n.set('x', 'loud'), /tone must be/);
  assert.equal(typeof n.refuse, 'undefined', 'no second writer of a refusal');
});

test('a transient message is role-set at creation and at each show, and clears when its time is up; onEnd runs only then', (tc) => {
  tc.mock.timers.enable({ apis: ['setTimeout'] }); // the page's timers run on the mocked clock: a tick is the wait
  let ended = 0;
  const m = notice({ level: 'assertive', className: 'alarm', ms: 20 });
  assert.equal(m.root.getAttribute('role'), 'alert', 'the region exists (with its role) before any text');
  m.show('trial passed', { onEnd: () => { ended += 1; } });
  assert.equal(m.root.textContent, 'trial passed');
  assert.equal(m.root.title, 'trial passed', 'the full message is the title (a clipped line keeps its words)');
  m.show('recorded', { level: 'polite', onEnd: () => { ended += 1; } });
  assert.equal(m.root.getAttribute('role'), 'status', 'the level of this show is its role');
  tc.mock.timers.tick(60);
  assert.equal(m.root.textContent, '', 'cleared after its time');
  assert.equal(m.root.title, '');
  assert.equal(ended, 1, 'onEnd ran once: the timer that cleared it, not the replaced show');
});

test('a sticky message holds until the next show or clear, and a replaced timer does not clear the newer words', (tc) => {
  tc.mock.timers.enable({ apis: ['setTimeout'] }); // the page's timers run on the mocked clock: a tick is the wait
  const m = notice({ level: 'polite', ms: 20 });
  m.show('first', { sticky: true });
  tc.mock.timers.tick(40);
  assert.equal(m.root.textContent, 'first', 'sticky: no timer');
  m.show('second', { ms: 60 });
  m.show('third', { ms: 0 });
  tc.mock.timers.tick(100);
  assert.equal(m.root.textContent, 'third', 'a newer show cancels the older timer');
  m.clear();
  assert.equal(m.root.textContent, '');
});

test('a toast keeps its words when it ends: only its shown class goes (the desk fades it out with them)', (tc) => {
  tc.mock.timers.enable({ apis: ['setTimeout'] }); // the page's timers run on the mocked clock: a tick is the wait
  const t = notice({ level: 'polite', className: 'toast', shownClass: 'on', ms: 20, keepText: true });
  t.show('hold Shift to snap');
  assert.equal(t.root.classList.contains('on'), true);
  tc.mock.timers.tick(60);
  assert.equal(t.root.classList.contains('on'), false);
  assert.equal(t.root.textContent, 'hold Shift to snap', 'the words stay while the toast fades');
});

test('a container that is a notice by its content takes its level’s role only', () => {
  const badge = document.createElement('div');
  assert.equal(liveNode(badge, 'polite'), badge);
  assert.equal(badge.getAttribute('role'), 'status');
  liveNode(badge, 'assertive');
  assert.equal(badge.getAttribute('role'), 'alert');
  assert.throws(() => liveNode(badge, 'loud'), /level must be/);
});

test('the reason line: one line, set to the gate’s reason, nothing when it may run', () => {
  const r = reasonLine();
  r.set('Power is off');
  assert.equal(r.root.textContent, 'Power is off');
  assert.equal(r.text(), 'Power is off');
  r.set(null);
  assert.equal(r.root.textContent, '');
  assert.equal(r.text(), '');
});

test('a progress row is not live by default (its words change per frame); live: true makes it role=status for milestones', () => {
  const p = progress();
  assert.equal(p.root.getAttribute('role'), null, 'a per-frame row is not announced');
  assert.equal(progress({ live: true }).root.getAttribute('role'), 'status', 'a milestone row is');
  p.show({ value: 0.5, max: 1, text: 'planning…' });
  assert.equal(p.root.textContent.includes('planning…'), true);
  p.show(null);
  assert.equal(p.root.hidden, true);
});

test('a state word is text in a node with no role', () => {
  const node = document.createElement('span');
  stateWord(node, 'balancing');
  assert.equal(node.textContent, 'balancing');
  assert.equal(node.getAttribute('role'), null);
});
