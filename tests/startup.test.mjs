// The control page's startup bar's plumbing: the stages (web/control/startup.js), the downloads'
// bytes (hwc/web/shared/fetchbytes.js) and the host's build steps over the line (web/control/link.js).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { decodedTotal, fetchBytes, makeTally, parseJson } from 'hwc/shared/fetchbytes.js';
import { makeStartup } from '../web/control/startup.js';

const STAGES = [['a', 'A', 1], ['b', 'B', 3]];
const clock = () => { const c = { t: 0, now: () => c.t }; return c; };

test('the total is the stages weighted, moves only with their signals, and never goes back', () => {
  const c = clock(), s = makeStartup({ stages: STAGES, now: c.now, stallMs: 1000 });
  assert.equal(s.view().total, 0);
  s.begin('a');
  assert.equal(s.view().total, 0); // begun: nothing measured yet
  s.bytes('a', 50, 100);
  assert.equal(s.view().total, 0.5 / 4);
  s.bytes('a', 40, 100); // a later chunk cannot be fewer bytes, but a fraction never shrinks either
  assert.equal(s.view().total, 0.5 / 4);
  s.bytes('a', 10, null); // no size known: bytes, no fraction
  assert.match(s.view().stages[0].detail, /^0\.00 MB/);
  s.end('a');
  s.steps('b', 1, 3, 'two');
  assert.equal(s.view().total, (1 + 3 / 3) / 4);
  s.steps('b', 0, 3, 'one'); // the host's build started over: the bar does not
  assert.equal(s.view().total, 2 / 4);
  assert.equal(s.view().current.id, 'b');
  s.end('b');
  const v = s.view();
  assert.ok(v.done && v.total === 1 && !v.current);
  s.bytes('a', 1, 2); // a stage that is done stays done
  assert.equal(s.view().stages[0].state, 'done');
  s.reopen('b', 'the host went away — reconnecting'); // ... unless its line dropped: waiting again
  assert.equal(s.view().stages[1].state, 'active');
  assert.equal(s.view().total, 1); // the bar stays where it was
  s.end('b', 'hello');
  assert.ok(s.view().done);
});

test('times per stage; a stall is no progress for stallMs, a word without progress does not count', () => {
  const c = clock(), s = makeStartup({ stages: STAGES, now: c.now, stallMs: 1000 });
  s.begin('a', '', 0);
  c.t = 400;
  s.end('a');
  s.begin('b');
  c.t = 900;
  s.wait('b', 'no host at this address'); // retrying: not progress
  assert.equal(s.view().stalled, 0);
  c.t = 1500;
  assert.equal(s.view().stalled, 1100);
  assert.equal(s.view().stages[1].detail, 'no host at this address');
  s.note('b', 'something arrived');
  assert.equal(s.view().stalled, 0);
  assert.deepEqual(s.view().stages.map((x) => x.ms), [400, 1100]);
});

test('a failure stops the startup at the stage under way, with its message', () => {
  const c = clock(), s = makeStartup({ stages: STAGES, now: c.now, stallMs: 1000 });
  s.begin('a');
  s.fail(null, 'model.glb: HTTP 404');
  c.t = 5000;
  const v = s.view();
  assert.deepEqual(v.error, { id: 'a', label: 'A', message: 'model.glb: HTTP 404' });
  assert.equal(v.stalled, 0); // failed, not stalled
  assert.equal(v.stages[0].state, 'failed');
  assert.throws(() => s.begin('nope'), /one of a,b/);
});

const body = (chunks) => new ReadableStream({ start(c) { for (const x of chunks) c.enqueue(new Uint8Array(x)); c.close(); } });
const reply = (chunks, headers = {}, status = 200) => async () => new Response(status === 200 ? body(chunks) : null,
  { status, headers });

test('a gzipped file counts its decoded bytes against X-Decoded-Length; else Content-Length, if not encoded', async () => {
  const h = (o) => new Headers(o);
  assert.equal(decodedTotal(h({ 'X-Decoded-Length': '37062580', 'Content-Length': '15804724', 'Content-Encoding': 'gzip' })), 37062580);
  assert.equal(decodedTotal(h({ 'Content-Length': '11148' })), 11148);
  assert.equal(decodedTotal(h({ 'Content-Length': '99', 'Content-Encoding': 'gzip' })), null); // an older host: unknown
  const seen = [];
  const got = await fetchBytes('/x', (l, t) => seen.push([l, t]),
    { get: reply([[1, 2, 3], [4, 5]], { 'X-Decoded-Length': '5', 'Content-Encoding': 'gzip' }) });
  assert.deepEqual([...got], [1, 2, 3, 4, 5]);
  assert.deepEqual(seen, [[0, 5], [3, 5], [5, 5]]);
  for (const said of ['4', '9']) { // a body longer or shorter than its header said: what came
    const b = await fetchBytes('/x', () => {}, { get: reply([[1, 2, 3], [4, 5]], { 'Content-Length': said }) });
    assert.deepEqual([...b], [1, 2, 3, 4, 5]);
  }
  assert.equal(await fetchBytes('/opt', () => {}, { optional: true, get: reply([], {}, 404) }), null);
  await assert.rejects(fetchBytes('/rig.json', () => {}, { get: reply([], {}, 500) }), /rig\.json: HTTP 500/);
  assert.deepEqual(parseJson(new TextEncoder().encode('{"a":1}')), { a: 1 });
  assert.equal(parseJson(null), null);
});

test('several downloads as one: no total until every size is known', () => {
  const told = [];
  const t = makeTally(['rig.json', 'model.glb'], (...a) => told.push(a));
  t.part(0)(0, 100);
  t.part(0)(50, 100);
  t.part(1)(0, 300);
  t.part(1)(30, 300);
  t.end(0);
  assert.deepEqual(told, [[0, null, 0, ['model.glb']], [50, null, 0, ['model.glb']], [50, 400, 0, []], [80, 400, 0, []],
    [80, 400, 1, []]]);
});

test('the line asks for the build steps and hands them on before the hello', async (t) => {
  t.mock.timers.enable({ apis: ['setInterval', 'setTimeout'] }); // web/control/link.js's silence watchdog would keep node alive
  const sockets = [];
  globalThis.location = { protocol: 'http:', host: 'felix:8730' };
  globalThis.document = { hidden: false, addEventListener() {} };
  globalThis.requestAnimationFrame = () => 0;
  globalThis.WebSocket = class { constructor(url) { this.url = url; sockets.push(this); } };
  const { makeLink } = await import('../web/control/link.js');
  const heard = [];
  makeLink({ onOpen: () => heard.push('open'), onWarming: (m) => heard.push(m.name), onHello: () => heard.push('hello') });
  const [ws] = sockets;
  assert.equal(ws.url, 'ws://felix:8730/ws?progress=1&role=gui'); // a person's page (host/session/leasing.py)
  ws.onopen();
  for (const m of [{ type: 'warming', step: 4, of: 5, name: 'motion space' }, { type: 'hello' }]) ws.onmessage({ data: JSON.stringify(m) });
  assert.deepEqual(heard, ['open', 'motion space', 'hello']);
});
