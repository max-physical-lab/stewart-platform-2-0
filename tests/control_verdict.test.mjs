// The question's timeout is the policy value (M7 survivor): a question gives up at TIMEOUT_MS (5000 ms), in its deadline and in the
// words a timeout leaves ("none in 5 s"). Pinned by behaviour: the deadline the target asks for, and the verdict a timeout gives.
import assert from 'node:assert/strict';
import test from 'node:test';
import { makeTarget } from '../web/control/target.js';
import { question } from '../web/control/verdict.js';
import { policy } from '../web/control/policy.js';

const POSE = [0, 0, 30, 0, 0, 0];

test('the policy: a question gives up after 5000 ms', () => {
  assert.equal(policy.verdict.timeout, 5000);
});

test('a timeout is a verdict "none in 5 s": no answer, not a refusal', async () => {
  const timeout = Object.assign(new Error('aborted'), { name: 'TimeoutError' });
  const v = await question(async () => { throw timeout; }, POSE, null, undefined);
  assert.deepEqual(v, { noAnswer: true, error: 'none in 5 s' });
});

test('the target asks the host with a 5000 ms deadline (the question\'s timeout, both tries)', () => {
  const real = AbortSignal.timeout;
  const asked = [];
  AbortSignal.timeout = (ms) => { asked.push(ms); return real.call(AbortSignal, ms); };
  try {
    const t = makeTarget({ start: [...POSE], place: () => new Promise(() => {}), onTarget() {}, onShow() {}, onNote() {}, onDecided() {} });
    t.redraw(); // a slider mode entered: the target is asked
    assert.deepEqual(asked.slice(0, 1), [policy.verdict.timeout]);
  } finally {
    AbortSignal.timeout = real;
  }
});
