// The routines page's data view (web/control/script/hubdata.js, rundata.js): both machines' recorded runs, each labelled with its machine; a run of this hub deleted
// with the verb (two presses, no lease: the gate holds nothing but the link), a run of the other hub is a link to that hub's own page; a run read from the hub that
// recorded it and drawn as its pose against time.
import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const { hubsToRead, readHubs, readRun } = await import('hwc/control/script/hubdata.js');
const { makeRunData, poseSeries } = await import('hwc/control/script/rundata.js');
const { createGate } = await import('hwc/control/gate/gate.js');
const { setVerbs, rowOf } = await import('hwc/control/verbmsg.js');
const { cmd } = await import('hwc/control/proto/cmd.js');

const HUBS = { hubs: [
  { name: 'sim', url: 'http://h:8730/control.html', port: 8730, view: null, self: true, up: true, kind: 'emu' },
  { name: 'real', url: 'http://h:8731/control.html', port: 8731, view: null, self: false, up: true, kind: 'real' },
  { name: 'both', url: 'http://h:8731/control.html?view=both', port: 8731, view: 'both', self: false, up: true, kind: 'real' },
  { name: 'dead', url: 'http://h:8799/control.html', port: 8799, view: null, self: false, up: false } ] };
const run = (name, at) => ({ name, label: name, kind: 'script', duration_s: 6.5, ended: 'done', at, tape: { bytes: 2e6 }, doc: { bytes: 1e6 }, routine: { name: 'r', id: 'x' }, amp: 0.5 });
const answers = { '/api/hubs': HUBS, '/api/runs': { kind: 'emu', runs: [run('a', 3), run('c', 1)] }, 'http://h:8731/api/runs': { kind: 'real', runs: [run('b', 2)] } };
const get = async (url) => { if (!(url in answers)) throw new Error('HTTP 404'); return answers[url]; };

test('the hubs to read: this page\'s own first, the others that are up in their plain view; a page no hub lists is its own hub\'s only', () => {
  assert.deepEqual(hubsToRead(HUBS).map((h) => [h.name, h.origin, h.self]), [['sim', '', true], ['real', 'http://h:8731', false]]);
  assert.deepEqual(hubsToRead({ hubs: [] }).map((h) => [h.name, h.origin, h.self]), [['this hub', '', true]]);
  assert.deepEqual(hubsToRead(null).map((h) => h.self), [true]);
});

test('each hub is read at its own origin and carries its kind; one that does not answer says so and the others are still read', async () => {
  const got = await readHubs({ get });
  assert.deepEqual(got.map((h) => [h.kind, h.runs.map((r) => r.name), h.error]), [['emu', ['a', 'c'], null], ['real', ['b'], null]]);
  const old = await readHubs({ get: async (u) => { if (u.endsWith('8731/api/runs')) throw new Error('HTTP 404'); return get(u); } });
  assert.equal(old[1].runs.length, 0);
  assert.equal(old[1].error, 'No runs from real');
  assert.equal(old[0].runs.length, 2);
  assert.equal(await readRun({ origin: 'http://h:8731' }, 'a b', { get: async (u) => u }), 'http://h:8731/runs/a%20b.json');
});

test('when /api/hubs does not answer, this hub is still read and the failure is an error row of its own', async () => {
  const got = await readHubs({ get: async (u) => { if (u === '/api/hubs') throw new Error('HTTP 500'); return get(u); } });
  const failed = got.filter((h) => h.error);
  assert.equal(failed.length, 1);
  assert.equal(failed[0].error, 'Couldn\'t list the machines');
  assert.deepEqual(failed[0].runs, []);
  assert.deepEqual(got.filter((h) => !h.error).map((h) => h.runs.map((r) => r.name)), [['a', 'c']]);
});

test('a run\'s pose series is at most 600 points, keeps the last sample and the run\'s length', () => {
  const n = 5000, doc = { t: Array.from({ length: n }, (_, i) => i / 200), base: Array.from({ length: n }, (_, i) => ({ pose: [i, 0, 0, 0, 0, 0] })) };
  const s = poseSeries(doc);
  assert.ok(s.t.length <= 601 && s.t.at(-1) === doc.t.at(-1) && s.end === doc.t.at(-1) && s.line === true && s.hi === s.lo);
  assert.deepEqual(poseSeries({ t: [0], base: [{ pose: [0, 0, 0, 0, 0, 0] }] }).end, 1); // (a one-sample run: a scale, not a divide by zero)
});

function build() {
  setVerbs(JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8')));
  cmd.setRefusalSink(() => {});
  const sent = [], said = [];
  const gate = createGate(() => ({ up: true, paused: false, off: false, state: undefined, lead: null, readiness: null, row: rowOf }));
  const d = makeRunData({ send: (m) => { sent.push(m); return true; }, gate, say: { set: (t, tone) => said.push([t, tone]) }, readHubs: () => readHubs({ get }), readRun: async () => ({ t: [0, 1], base: [{ pose: [0, 0, 0, 0, 0, 0] }, { pose: [1, 0, 0, 0, 0, 0] }] }) });
  return { d, sent, said, gate };
}
const labels = (root) => [...root.querySelectorAll('.rrun')].map((li) => [li.querySelector('.rkind').textContent, li.querySelector('strong').textContent]);

test('runs of both machines are listed newest first, each labelled emu or real', async () => {
  const { d } = build();
  await d.refresh();
  assert.deepEqual(labels(d.root), [['emu', 'a'], ['real', 'b'], ['emu', 'c']]);
});

test('Delete of this hub\'s run is two presses then the runs.delete verb (no lease, no power); the other hub\'s run has a link to that hub\'s page instead', async () => {
  const { d, sent, said, gate } = build();
  await d.refresh();
  const rows = [...d.root.querySelectorAll('.rrun')];
  assert.equal(gate.why('runs.delete'), null);
  const del = [...rows[0].querySelectorAll('button')].find((b) => b.textContent === 'Delete');
  del.dispatchEvent(new Event('click'));
  assert.equal(sent.length, 0);
  assert.equal(said.at(-1)[0], 'Press Delete again');
  del.dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(({ type, action, name }) => ({ type, action, name })), [{ type: 'runs', action: 'delete', name: 'a' }]);
  assert.equal([...rows[1].querySelectorAll('button')].some((b) => b.textContent === 'Delete'), false);
  assert.equal(rows[1].querySelector('a.rdl[href$="/script.html"]').getAttribute('href'), 'http://h:8731/script.html');
  assert.equal(rows[1].querySelector('a[download]').getAttribute('href'), 'http://h:8731/runs/b.json');
});

test('forget (the line down) clears the list and the open detail, like the Recorder', async () => {
  const { d } = build();
  await d.refresh();
  [...d.root.querySelectorAll('.rrun')][0].querySelectorAll('button')[0].dispatchEvent(new Event('click'));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(d.root.querySelector('.rdetail').hidden, false);
  d.forget();
  assert.deepEqual(labels(d.root), [], 'no stale rows of the old line');
  assert.equal(d.root.querySelector('.rdetail').hidden, true, 'no open detail of the old line');
});

test('inspecting a run says what it is and reads its document from the hub that recorded it', async () => {
  const { d } = build();
  await d.refresh();
  [...d.root.querySelectorAll('.rrun')][1].querySelectorAll('button')[0].dispatchEvent(new Event('click'));
  await new Promise((r) => setTimeout(r, 0));
  const detail = d.root.querySelector('.rdetail');
  assert.equal(detail.hidden, false);
  assert.match(detail.textContent, /real · .*6\.5 s · Finished/);
});
