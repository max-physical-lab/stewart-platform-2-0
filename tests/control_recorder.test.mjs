// The Recorder window (web/control/panels/recorder.js): its two verbs' messages, what a frame's host.recording shows (and that a control the rig lacks stays
// hidden through it), the catalogue's rows (two presses to delete; no gate subscription left behind by a redraw) and the player letting go of a run that is gone.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const { recorderPanel } = await import('../web/control/panels/recorder.js');
const { createGate } = await import('../web/control/gate/gate.js');
const { setVerbs, rowOf } = await import('../web/control/verbmsg.js');
const { cmd } = await import('../web/control/proto/cmd.js');

const rows = (f) => JSON.parse(readFileSync(new URL(f, import.meta.url), 'utf8'));
const PLATFORM = rows('./verb_rows_platform.json'), CRANK = rows('./verb_rows_crank.json');
const gateOf = () => createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));

function build(table) {
  setVerbs(table);
  cmd.setRefusalSink(() => {});
  const sent = [];
  let grown = 0;
  const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.end ?? []), ...(o.body ?? [])); const g = document.createElement('button'); g.className = 'grow'; g.addEventListener('click', () => { grown += 1; o.sized?.('l'); }); root.append(g); return { root, body: root, size: () => 'm', show() {} }; } }; // (the desk's own return: root, body, size(), show; its ⤢ steps the window up)
  const gate = gateOf();
  const panel = recorderPanel(desk, (m) => { sent.push(m); return true; }, gate);
  const root = panel.win.root;
  const button = (label) => [...root.querySelectorAll('button')].find((b) => b.textContent === label);
  const press = (label) => button(label).dispatchEvent(new Event('click'));
  return { panel, sent, root, button, press, gate, grown: () => grown };
}
const run = (name) => ({ name, label: name, kind: 'session', duration_s: 4.2, ended: 'ended', events: 3, tape: { bytes: 2e6 }, doc: { bytes: 1e6 } });

test('Record sends rec.start (with the typed name), End recording sends rec.end; a frame says which of the two shows', () => {
  const t = build(PLATFORM);
  t.root.querySelector('.rec-name').value = 'bench-1';
  t.press('Record');
  assert.deepEqual(t.sent.splice(0).map(({ type, action, name }) => ({ type, action, name })), [{ type: 'rec', action: 'start', name: 'bench-1' }]);
  t.panel.update({ recording: { name: 'bench-1', kind: 'session', t: 3.2 } });
  assert.equal(t.button('Record').hidden, true);
  assert.equal(t.button('End recording').hidden, false);
  t.press('End recording');
  assert.equal(t.sent.at(-1).type, 'rec');
  assert.equal(t.sent.at(-1).action, 'end');
  t.panel.update({ recording: { name: 'e1', kind: 'script', t: 1 } }); // a script's own recording: not this window's to end
  assert.equal(t.button('End recording').hidden, true);
  t.panel.update({ recording: null });
  assert.equal(t.button('Record').hidden, false);
});

test('on the crank rig (no rec rows) Record and End stay hidden through every frame', () => {
  const t = build(CRANK);
  for (const host of [{ recording: null }, { recording: { name: 'x', kind: 'session', t: 1 } }, {}]) {
    t.panel.update(host);
    assert.equal(t.button('Record').hidden, true);
    assert.equal(t.button('End recording').hidden, true);
  }
});

test('Delete takes two presses; a redraw of the catalogue leaves no gate subscription behind; the player lets go of a run that is gone', () => {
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
  assert.match(t.root.textContent, /press Delete again to move b? ?a? ?to the trash|press Delete again to move a to the trash/);
  del().dispatchEvent(new Event('click'));
  assert.deepEqual(t.sent.map(({ type, action, name }) => ({ type, action, name })), [{ type: 'runs', action: 'delete', name: 'a' }]);
  // play b, then the catalogue says b is gone: the player is let go (its frame has no src)
  [...t.root.querySelectorAll('button')].filter((b) => b.textContent === 'Play')[1].dispatchEvent(new Event('click'));
  assert.equal(t.grown(), 1, 'the window steps up to its large size to show the player');
  t.panel.runs({ runs: [run('a')], deleted: 'b' });
  assert.equal(t.root.querySelector('.rec-player').hidden, true);
  assert.match(t.root.textContent, /b moved to the trash/);
});

test('a saved routine no run has played is listed first with no Play; a run of a routine says which; a `runs` message without routines leaves only the runs', () => {
  const t = build(PLATFORM);
  const rt = (name, state, extra = {}) => ({ name, id: `id-${name}`, state, runs: state === 'ran' ? 1 : 0, duration_us: 12e6, recipe: { gen: 'sweep' }, ...extra });
  t.panel.runs({ runs: [{ ...run('wobble-0101'), routine: { name: 'wobble', id: 'id-wobble' }, amp: 0.5 }], routines: [rt('wobble', 'ran'), rt('fresh', 'unrun'), rt('torn', 'unrun', { error: 'damaged' })] });
  const lis = [...t.root.querySelectorAll('.rec-list li')];
  assert.equal(lis.length, 2, 'one unrun routine and one run (a ran routine and an unreadable one have no row of their own)');
  assert.match(lis[0].textContent, /fresh.*not run yet.*12\.0 s · sweep/);
  assert.equal([...lis[0].querySelectorAll('button')].length, 0, 'no Play, no Delete: it has no run');
  assert.match(lis[1].textContent, /routine wobble · amp 0\.50/);
  t.panel.runs({ runs: [] });
  assert.match(t.root.querySelector('.rec-list').textContent, /no recorded runs yet/);
});

test('forget(): a down on the same hub keeps the catalogue; after the line moves the catalogue, the run playing and an armed Delete are gone; Plan opens the new machine\'s routines page', async () => {
  const { hubTarget } = await import('../web/control/hubtarget.js');
  let url = new URL('http://h:8730/control.html'); // the page's address and its history (hubtarget.js keeps the line's hub in ?hub=)
  globalThis.location = new Proxy({}, { get: (_, k) => url[k] });
  globalThis.history = { state: null, replaceState(_s, _t, u) { url = new URL(String(u), url); } };
  try {
    const t = build(PLATFORM);
    t.panel.runs({ runs: [run('x')] });
    [...t.root.querySelectorAll('button')].find((b) => b.textContent === 'Play').dispatchEvent(new Event('click'));
    const player = t.root.querySelector('.rec-player');
    assert.equal(player.getAttribute('src'), '/replay.html?run=x', 'on the page\'s own hub: relative');
    t.panel.forget(); // a blip: the line comes back to the same hub
    assert.equal(player.getAttribute('src'), '/replay.html?run=x', 'the same hub: the run keeps playing');
    const del = () => [...t.root.querySelectorAll('button')].find((b) => b.textContent === 'Delete').dispatchEvent(new Event('click'));
    del(); // armed on this machine's 'x' (a name no other test asks to delete: inflight.js holds a repeat)
    hubTarget.set(8731); // the line moves (link.retarget), and its down (page.js forgetHost) comes before the new machine's hello
    t.panel.forget();
    assert.equal(player.hidden, true, 'the old machine\'s run closes');
    assert.equal([...t.root.querySelectorAll('button')].filter((b) => ['Play', 'Delete'].includes(b.textContent)).length, 0, 'no old row to press');
    t.panel.runs({ runs: [run('x')], routines: [{ name: 'fresh', id: 'id-fresh', state: 'unrun', runs: 0, duration_us: 12e6, recipe: { gen: 'sweep' } }] });
    const plan = [...t.root.querySelectorAll('a')].find((a) => a.textContent === 'Plan');
    assert.equal(plan?.getAttribute('href'), 'http://h:8731/script.html');
    t.sent.length = 0;
    del(); // the new machine's 'x': one press only arms it
    assert.equal(t.sent.filter((m) => m.action === 'delete').length, 0, 'an arming from the old machine does not carry over');
    [...t.root.querySelectorAll('button')].find((b) => b.textContent === 'Play').dispatchEvent(new Event('click'));
    assert.equal(player.getAttribute('src'), 'http://h:8731/replay.html?run=x', 'a run of the new catalogue plays from the new machine');
  } finally {
    hubTarget.set(8730);
    delete globalThis.location; // (dom.mjs does not install these: absent again, as before)
    delete globalThis.history;
  }
});
