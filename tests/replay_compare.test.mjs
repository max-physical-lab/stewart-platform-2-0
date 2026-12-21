// The comparison on the replay page (web/replay/compare.js): ?vs= read from the URL, B sampled at the time
// shown (linear, clamped), the difference of the two statistics, the warning for two commands that differ, and B read and checked.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { compareWords, deltas, loadVs, sameCommand, sampleAt, vsName } from '../web/replay/compare.js';

test('?vs= is the second run, a plain name; anything else is no comparison', () => {
  assert.equal(vsName('?run=a&vs=b'), 'b');
  assert.equal(vsName('?vs=real-emu.2'), 'real-emu.2');
  assert.equal(vsName('?vs=../x'), null);
  assert.equal(vsName(''), null);
});

test('B is sampled at the time shown: linear between its samples, held at both ends, nested rows too', () => {
  const ts = [0, 1, 2];
  assert.deepEqual(sampleAt(0.5, ts, [[0], [10], [20]]), [5]);
  assert.deepEqual(sampleAt(-1, ts, [[0], [10], [20]]), [0]);
  assert.deepEqual(sampleAt(9, ts, [[0], [10], [20]]), [20]);
  assert.deepEqual(sampleAt(0.5, [0, 1], [[[0, 0], [0, 0]], [[2, 4], [6, 8]]]), [[1, 2], [3, 4]]);
});

test('the statistics differ as B less A; a run too slow for a delay has no difference', () => {
  const a = { meta: { stat: { slow: false, delay_ms: 10, rms: 0.1, max: 0.5 } } };
  const b = { meta: { stat: { slow: false, delay_ms: 12, rms: 0.15, max: 0.4 } } };
  const d = deltas(a, b);
  assert.ok(Math.abs(d.delay_ms - 2) < 1e-12 && Math.abs(d.rms - 0.05) < 1e-12 && Math.abs(d.max + 0.1) < 1e-12);
  assert.equal(deltas(a, { meta: { stat: { slow: true } } }), null);
});

test('a run whose stat failed has no difference, on either side', () => {
  const a = { meta: { stat: { slow: false, delay_ms: 10, rms: 0.1, max: 0.5 } } };
  assert.equal(deltas(a, { meta: { stat: { error: "ValueError('x')" } } }), null);
  assert.equal(deltas({ meta: { stat: { error: "ValueError('x')" } } }, a), null);
});

test('two runs of one command root are the same command; different roots warn; a sim run has no identity to compare', () => {
  const a = { meta: { identity: { cmd_root: 'a'.repeat(40) } } };
  assert.equal(sameCommand(a, { meta: { identity: { cmd_root: 'a'.repeat(40) } } }), true);
  assert.equal(sameCommand(a, { meta: { identity: { cmd_root: 'b'.repeat(40) } } }), false);
  assert.equal(sameCommand(a, { meta: {} }), null);
  const words = compareWords('b', { meta: { stat: { slow: false, delay_ms: 10, rms: 0.1, max: 0.5 }, identity: a.meta.identity } },
    { meta: { stat: { slow: false, delay_ms: 11, rms: 0.1, max: 0.5 }, identity: { cmd_root: 'c'.repeat(40) } } });
  assert.match(words, /^vs b · Δdelay \+1\.00 ms/);
  assert.match(words, /not the same command$/);
});

test('B is read and checked: a read failure or an unplayable file is reported, not played', async () => {
  const robot = { id: 'x' };
  const ok = await loadVs('b', { fetchJson: async () => ({ t: [0, 1] }), robot, runProblem: () => null });
  assert.deepEqual(ok, { run: { t: [0, 1] } });
  const bad = await loadVs('b', { fetchJson: async () => ({}), robot, runProblem: () => 'the "t" must be finite' });
  assert.equal(bad.problem, 'b: the "t" must be finite');
  const gone = await loadVs('b', { fetchJson: async () => { throw new Error('HTTP 404'); }, robot, runProblem: () => null });
  assert.equal(gone.problem, 'could not read b: HTTP 404');
});

test('without an injected reader, B is read through the one HTTP wrapper (fetch.js), so its refusal is quoted the host way', async () => {
  const robot = { id: 'x' };
  globalThis.fetch = async () => ({ ok: false, status: 404, json: async () => ({ error: 'no such run file' }) });
  const gone = await loadVs('b', { robot, runProblem: () => null });
  assert.equal(gone.problem, 'could not read b: no such run file');
});
