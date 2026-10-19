// The ghost's questions to the host, paced for a drag (web/control/pace.js).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { GAP_MS, MAX_OUT, makePacer } from '../web/control/pace.js';

// A fake clock and timers; ask() answers when the test resolves it.
function rig() {
  let t = 0;
  const timers = [], asked = [], got = [], dropped = [];
  const later = (f, ms) => { timers.push({ at: t + ms, f }); return timers.length; };
  const ask = (q) => new Promise((resolve, reject) => asked.push({ q, resolve, reject }));
  const p = makePacer(ask, (a, q, lag) => got.push({ a, q, lag }), { now: () => t, later, onDrop: (q) => dropped.push(q) });
  const advance = async (ms) => {
    t += ms;
    for (const x of timers.splice(0)) if (x.at <= t) x.f(); else timers.push(x);
    await new Promise((r) => setImmediate(r));
  };
  return { p, asked, got, dropped, advance };
}

test('the latest wins and questions go at most every GAP_MS', async () => {
  const { p, asked, dropped, advance } = rig();
  p.want(1);
  assert.deepEqual(asked.map((a) => a.q), [1]); // the first at once
  p.want(2);
  p.want(3); // replaces 2 while it waits
  await advance(GAP_MS / 2);
  assert.equal(asked.length, 1);
  await advance(GAP_MS);
  assert.deepEqual(asked.map((a) => a.q), [1, 3]);
  assert.deepEqual(dropped, [2]); // the one replaced: told, never asked
});

test('an answer older than one handed on, or than a drop, is dropped; each carries its lag', async () => {
  const { p, asked, got, dropped, advance } = rig();
  p.want('a');
  await advance(GAP_MS);
  p.want('b');
  asked[1].resolve('B');
  await advance(5);
  asked[0].resolve('A'); // came back after b's: stale
  await advance(5);
  assert.deepEqual(got.map((g) => g.a), ['B']);
  assert.deepEqual(dropped, ['a']); // its answer stale: told
  assert.equal(got[0].lag, 5); // wanted at GAP_MS, answered 5 ms later
  await advance(GAP_MS);
  p.want('c'); // sent at once (the gap has passed)
  p.want('d'); // waits
  p.drop(); // e.g. the mode left the sliders: nothing asked before is handed on, nothing waits
  asked[2].resolve('C');
  await advance(GAP_MS);
  assert.equal(asked.length, 3);
  assert.deepEqual(got.map((g) => g.a), ['B']);
  assert.deepEqual(dropped, ['a', 'd', 'c']); // every question wanted ends once: d waiting, c's answer after the drop
});

test('no more than MAX_OUT in flight: the latest waits for an answer', async () => {
  const { p, asked, advance } = rig();
  for (let k = 0; k < MAX_OUT + 3; k++) { p.want(k); await advance(GAP_MS); }
  assert.equal(asked.length, MAX_OUT);
  assert.ok(p.busy());
  asked[0].resolve('x');
  await advance(1);
  assert.equal(asked.length, MAX_OUT + 1);
  assert.equal(asked.at(-1).q, MAX_OUT + 2); // the latest wanted, not the ones it replaced
});

test('a failed question, or an answer its handler chokes on, is told once and the pump goes on', async () => {
  let t = 0;
  const asked = [], errors = [];
  const ask = (q) => new Promise((resolve, reject) => asked.push({ q, resolve, reject }));
  const p = makePacer(ask, () => { throw new Error('draw failed'); },
    { now: () => t, later: setTimeout, onError: (e, q) => errors.push([e.message, q]) });
  p.want(1);
  asked[0].reject(new Error('HTTP 500'));
  await new Promise((r) => setImmediate(r));
  t += GAP_MS;
  p.want(2);
  asked[1].resolve('two');
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(errors, [['HTTP 500', 1], ['draw failed', 2]]);
  assert.ok(!p.busy());
});
