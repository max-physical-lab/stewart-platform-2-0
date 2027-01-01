// The Recorder window (web/control/panels/recorder.js): its two verbs' messages, what a frame's host.recording shows (and that a control the rig lacks stays
// hidden through it), the catalogue's rows (two presses to delete; no gate subscription left behind by a redraw) and the page's playback asked to let go of a run that is gone (the playback itself: control_playback.test.mjs).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const { recorderPanel } = await import('../web/control/panels/recorder.js');
const { createGate } = await import('hwc/control/gate/gate.js');
const { setVerbs, rowOf } = await import('../web/control/verbmsg.js');
const { cmd } = await import('../web/control/proto/cmd.js');

const rows = (f) => JSON.parse(readFileSync(new URL(f, import.meta.url), 'utf8'));
const PLATFORM = rows('./verb_rows.json');
const gateOf = () => createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));

function build(table) {
  setVerbs(table);
  cmd.setRefusalSink(() => {});
  const sent = [];
  const played = [], left = [];
  const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.end ?? []), ...(o.body ?? [])); return { root, body: root, size: () => 'm', show() {} }; } }; // (the desk's own return: root, body, size(), show)
  const gate = gateOf();
  const panel = recorderPanel(desk, (m) => { sent.push(m); return true; }, gate, { play: (n) => played.push(n), exit: () => left.push(true) });
  const root = panel.win.root;
  const button = (label) => [...root.querySelectorAll('button')].find((b) => b.textContent === label);
  const press = (label) => button(label).dispatchEvent(new Event('click'));
  return { panel, sent, root, button, press, gate, played, left };
}
const run = (name) => ({ name, label: name, kind: 'session', duration_s: 4.2, ended: 'ended', events: 3, tape: { bytes: 2e6 }, doc: { bytes: 1e6 } });

test('Record sends rec.start (with the typed name), End sends rec.end; a frame says which of the two shows', () => {
  const t = build(PLATFORM);
  t.root.querySelector('.rec-name input').value = 'bench-1';
  t.press('Record');
  assert.deepEqual(t.sent.splice(0).map(({ type, action, name }) => ({ type, action, name })), [{ type: 'rec', action: 'start', name: 'bench-1' }]);
  t.panel.update({ recording: { name: 'bench-1', kind: 'session', t: 3.2 } });
  assert.equal(t.button('Record').hidden, true);
  assert.equal(t.button('End').hidden, false);
  t.press('End');
  assert.equal(t.sent.at(-1).type, 'rec');
  assert.equal(t.sent.at(-1).action, 'end');
  t.panel.update({ recording: { name: 'e1', kind: 'script', t: 1 } }); // a script's own recording: not this window's to end
  assert.equal(t.button('End').hidden, true);
  t.panel.update({ recording: { name: 'real-auto', kind: 'auto', t: 5 } }); // the automatic one (the drives on): a Record takes the tap from it, nothing ends it here
  assert.equal(t.button('Record').hidden, false);
  assert.equal(t.button('End').hidden, true);
  t.panel.update({ recording: null });
  assert.equal(t.button('Record').hidden, false);
});


test('one line says what is recorded now, and the Auto switch is the host\'s: a press asks, the next frame shows it', () => {
  const t = build(PLATFORM);
  const line = () => t.root.querySelector('.rec-now').textContent, auto = () => t.button('Auto record').getAttribute('aria-pressed');
  const show = (auto_record, kind) => t.panel.update({ auto_record, recording: kind ? { name: 'x', kind, t: 12 } : null });
  show(true);
  assert.deepEqual([auto(), line()], ['true', 'Waiting for motion']);
  show(true, 'auto');
  assert.deepEqual([auto(), line()], ['true', 'Auto recording · 12 s']);
  show(true, 'session'); // Record took over: Auto stays as it was, for after End
  assert.deepEqual([auto(), line()], ['true', 'Recording · 12 s']);
  t.press('Auto record');
  assert.deepEqual(t.sent.splice(0).map(({ type, action, on }) => ({ type, action, on })), [{ type: 'rec', action: 'auto', on: false }]);
  assert.equal(auto(), 'true', 'as the host last said, until it says otherwise');
  show(false, 'session');
  assert.deepEqual([auto(), line()], ['false', 'Recording · 12 s']);
  show(false);
  assert.deepEqual([auto(), line()], ['false', 'Not recording']);
  assert.equal(t.button('Record').hidden, false);
});

test('Delete takes two presses; a redraw of the catalogue leaves no gate subscription behind; the playback is let go of a run that is gone', () => {
  const t = build(PLATFORM);
  const before = t.gate.subscribers();
  t.panel.runs({ runs: [run('a'), run('b')] });
  const withRows = t.gate.subscribers();
  for (let i = 0; i < 5; i += 1) t.panel.runs({ runs: [run('a'), run('b')] });
  assert.equal(t.gate.subscribers(), withRows, 'a redraw unbinds the rows it replaces');
  assert.ok(withRows > before);
  const del = () => [...t.root.querySelectorAll('button')].filter((b) => b.textContent === 'Delete')[0];
  del().dispatchEvent(new Event('click'));
  assert.equal(t.sent.length, 0, 'the first press only says what it will do');
  assert.match(t.root.textContent, /Press Delete again/);
  del().dispatchEvent(new Event('click'));
  assert.deepEqual(t.sent.map(({ type, action, name }) => ({ type, action, name })), [{ type: 'runs', action: 'delete', name: 'a' }]);
  // play b (the page's playback is asked, and says back which run plays), then the catalogue says b is gone: the playback is asked to leave it
  [...t.root.querySelectorAll('button')].filter((b) => b.textContent === 'Play')[1].dispatchEvent(new Event('click'));
  assert.deepEqual(t.played, ['b'], 'Play asks the page\'s playback for the run');
  t.panel.playing('b');
  assert.equal([...t.root.querySelectorAll('button')].filter((b) => b.textContent === 'Playing').length, 1, 'the row of the run that plays says so');
  t.panel.runs({ runs: [run('a')], deleted: 'b' });
  assert.equal(t.left.length, 1, 'the run is gone: the playback is asked to leave it');
  assert.match(t.root.textContent, /Moved to the trash/);
});

test('the list is the recordings, newest first, by title, time, length and how each ended; the automatic ones are folded at the end; no file name, no size', () => {
  const t = build(PLATFORM);
  const at = new Date(2026, 11, 22, 9, 5).getTime() / 1000;
  t.panel.runs({ runs: [{ ...run('real-sn-1-auto-1222-090500'), title: 'Automatic', auto: true, at }, { ...run('wobble-1222'), title: 'wobble', auto: false, at, ended: 'done', routine: { name: 'wobble', id: 'x' } }],
    routines: [{ name: 'fresh', id: 'f', state: 'unrun', runs: 0, duration_us: 12e6, recipe: { gen: 'sweep' } }] });
  const [asked, auto] = t.root.querySelectorAll('.rec-list');
  assert.equal(asked.querySelectorAll('li').length, 1);
  assert.equal(asked.querySelector('strong').textContent, 'wobble');
  assert.equal(asked.querySelector('.muted').textContent, '12/22 09:05 · 4.2 s · Finished');
  assert.equal(auto.querySelectorAll('li').length, 1);
  const group = t.root.querySelector('details');
  assert.equal(group.hidden, false);
  assert.equal(group.getAttribute('open'), null, 'folded until opened');
  assert.match(group.textContent, /Automatic \(1\)/);
  assert.doesNotMatch(t.root.textContent, /sn-1|\bMB\b|events|fresh\b|not run yet/);
  t.panel.runs({ runs: [] });
  assert.match(t.root.querySelector('.rec-list').textContent, /No recordings yet/);
  assert.equal(group.hidden, true);
});

test('the line going down or moving to another machine forgets the catalogue and an armed Delete', async () => {
  const { hubTarget } = await import('../web/control/hubtarget.js');
  let url = new URL('http://h:8730/control.html'); // the page's address and its history (hubtarget.js keeps the line's hub in ?hub=)
  globalThis.location = new Proxy({}, { get: (_, k) => url[k] });
  globalThis.history = { state: null, replaceState(_s, _t, u) { url = new URL(String(u), url); } };
  try {
    const t = build(PLATFORM);
    t.panel.runs({ runs: [run('x')] });
    [...t.root.querySelectorAll('button')].find((b) => b.textContent === 'Play').dispatchEvent(new Event('click'));
    const del = () => [...t.root.querySelectorAll('button')].find((b) => b.textContent === 'Delete').dispatchEvent(new Event('click'));
    del(); // armed on this machine's 'x' (a name no other test asks to delete: inflight.js holds a repeat)
    hubTarget.set(8731); // the line moves (link.retarget), and its down (web/control/page.js forgetHost) comes before the new machine's hello
    t.panel.forget();
    assert.doesNotMatch(t.root.textContent, /Press Delete again/, 'the old machine\'s arming note goes too');
    assert.equal([...t.root.querySelectorAll('button')].filter((b) => ['Play', 'Delete'].includes(b.textContent)).length, 0, 'no old row to press');
    t.panel.runs({ runs: [run('x')] });
    t.sent.length = 0;
    del(); // the new machine's 'x': one press only arms it
    assert.equal(t.sent.filter((m) => m.action === 'delete').length, 0, 'an arming from the old machine does not carry over');
  } finally {
    hubTarget.set(8730);
    delete globalThis.location; // (dom.mjs does not install these: absent again, as before)
    delete globalThis.history;
  }
});
