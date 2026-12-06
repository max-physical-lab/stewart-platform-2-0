// web/control/hubtarget.js: the hub this tab's line talks to. A kept ?hub= is followed at load only to a hub a press could move to
// (a sibling of the page's build, up, its plain view); per-machine URLs are relative on the page's own hub and absolute on another.
import assert from 'node:assert/strict';
import test from 'node:test';

// the page's address as a browser keeps it (WHATWG URL: an IPv6 host name keeps its brackets) and history.replaceState on it
let url = new URL('http://h:8730/control.html');
globalThis.location = new Proxy({}, { get: (_, k) => url[k] });
globalThis.history = { state: null, replaceState(_s, _t, u) { url = new URL(String(u), url); } };
const at = (u) => { url = new URL(u); };
const fresh = async (url) => { at(url); return (await import(`../web/control/hubtarget.js?${Math.random()}`)).hubTarget; };
const HUBS = { hubs: [
  { name: 'sim', port: 8730, view: null, self: true, up: true, sha: 'a' },
  { name: 'real', port: 8731, view: null, self: false, up: true, sha: 'a' },
  { name: 'both', port: 8731, view: 'both', self: false, up: true, sha: 'a' }] };
const get = (doc) => () => Promise.resolve(doc);

test('on the page\'s own hub the URLs are relative; on a sibling they name it', async () => {
  const t = await fetch_('http://h:8730/control.html');
  assert.equal(t.origin(), '');
  assert.equal(t.wsUrl('?x=1'), 'ws://h:8730/ws?x=1');
  t.set(8731);
  assert.equal(location.search, '?hub=8731');
  assert.equal(t.origin(), 'http://h:8731');
  assert.equal(t.wsUrl(), 'ws://h:8731/ws');
  t.set(8730);
  assert.equal(location.search, '', 'back on its own hub: the parameter goes');
});

test('an IPv6 host keeps its brackets once', async () => {
  const t = await fetch_('http://[::1]:8730/control.html?hub=8731');
  assert.equal(t.origin(), 'http://[::1]:8731');
});

test('a kept ?hub= is followed only to a sibling of the page\'s build that is up, in the plain view', async () => {
  const cases = [
    ['a sibling of the build, up', 'http://h:8730/control.html?hub=8731', HUBS, null, 8731],
    ['another build', 'http://h:8730/control.html?hub=8731', { hubs: HUBS.hubs.map((h) => (h.port === 8731 ? { ...h, sha: 'b' } : h)) }, null, 8730],
    ['down', 'http://h:8730/control.html?hub=8731', { hubs: HUBS.hubs.map((h) => (h.port === 8731 ? { ...h, up: false } : h)) }, null, 8730],
    ['not a hub', 'http://h:8730/control.html?hub=22', HUBS, null, 8730],
    ['out of range', 'http://h:8730/control.html?hub=99999', HUBS, null, 8730],
    ['a view page', 'http://h:8730/control.html?view=both&hub=8731', HUBS, 'both', 8730],
    ['no answer', 'http://h:8730/control.html?hub=8731', null, null, 8730],
  ];
  for (const [what, url, doc, view, port] of cases) {
    const t = await fetch_(url);
    await t.settle({ get: doc ? get(doc) : () => Promise.reject(new Error('down')), view });
    assert.equal(t.port(), port, what);
    if (port === 8730) assert.ok(!new URLSearchParams(location.search).has('hub'), `${what}: the parameter is dropped`);
  }
});

async function fetch_(url) { return fresh(url); }

test('the page settles a kept ?hub= before its line dials (start.js)', async () => {
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(new URL('../web/control/start.js', import.meta.url), 'utf8');
  const settled = src.indexOf('await hubTarget.settle()'), dialed = src.indexOf('makeLink(');
  assert.ok(settled > 0 && dialed > settled, 'start.js awaits hubTarget.settle() before makeLink()');
});

test('a /api/hubs that does not answer is given up after policy.hub.settle; a page no hub served keeps its own hub', async () => {
  const { policy } = await import('../web/control/policy.js');
  const asked = [], made = [], seen = [], timeout = AbortSignal.timeout, fetch0 = globalThis.fetch;
  AbortSignal.timeout = (ms) => { // a deadline that runs out later, as the browser's does
    asked.push(ms); const c = new AbortController(); setTimeout(() => c.abort(new Error('timed out')), 0); made.push(c.signal); return c.signal;
  };
  globalThis.fetch = (_u, opts) => new Promise((_, no) => { // never answers: only its deadline ends it
    const signal = opts?.signal;
    seen.push(signal);
    if (!signal) no(new Error('no deadline')); // (the page would wait for ever: the assertion below says so, at once)
    else if (signal.aborted) no(signal.reason);
    else signal.addEventListener('abort', () => no(signal.reason));
  });
  try {
    const t = await fetch_('http://h:8730/control.html?hub=8731');
    await t.settle({ view: null }); // the default get: the page's own /api/hubs, with its deadline
    assert.deepEqual(asked, [policy.hub.settle]);
    assert.equal(seen.length, 1);
    assert.ok(seen[0] && seen[0] === made[0], 'the fetch carries the deadline');
    assert.equal(t.port(), 8730, 'no answer: the own hub, not a page held on connecting');
    AbortSignal.timeout = undefined; // a browser without it: the default get throws before its fetch, and that is a refusal too
    const u = await fetch_('http://h:8730/control.html?hub=8731');
    await u.settle({ view: null });
    assert.equal(u.port(), 8730, 'a throwing get: the own hub, settle() does not reject');
  } finally {
    AbortSignal.timeout = timeout;
    globalThis.fetch = fetch0;
  }
  const t = await fetch_('http://localhost:8730/control.html?hub=8731'); // loaded by a name the hubs table does not list: no self row
  await t.settle({ get: get({ hubs: HUBS.hubs.map((h) => ({ ...h, self: false })) }), view: null });
  assert.equal(t.port(), 8730);
});
