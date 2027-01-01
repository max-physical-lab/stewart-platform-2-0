// The routines page's compile loop (web/control/script/compileloop.js): an edit is compiled once the hands rest, only the newest ask's answer is shown, a
// superseded ask ends nothing, an interrupted one is asked again once, a refused one is an answer with its reason, and an answer to a form that has since
// been edited is not the form's. The clock is the test's: no timer runs.
import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import assert from 'node:assert/strict';
import test from 'node:test';
import { useVerbRows } from './control_rows.mjs';
import { noAsk } from './wire_ask.mjs';
import { makePlan } from 'hwc/control/script/compileloop.js';
import { inflight } from 'hwc/control/proto/inflight.js';

useVerbRows();

function rig() {
  const sent = [], timers = [];
  const changes = [];
  const plan = makePlan({
    send: (m) => { sent.push(m); return true; },
    refused: (r) => changes.push(['refused', r.message]),
    changed: () => changes.push(['changed']),
    after: (fn) => { timers.push(fn); return timers.length; },
    clear: (id) => { if (id) timers[id - 1] = null; },
  });
  const fire = () => { const fn = timers.filter(Boolean).at(-1); timers.length = 0; fn?.(); };
  return { plan, sent, fire, changes };
}
const data = { id: 'a'.repeat(64) };
const answer = (req, extra = {}) => ({ type: 'routines', action: 'compiled', req, id: `cli-${req}`, ok: true, data, ...extra });

test('an edit waits for the hands to rest, then asks once with a sequence', () => {
  const { plan, sent, fire } = rig();
  plan.edit('sweep', { secs: 5 });
  plan.edit('sweep', { secs: 6 }); // the first timer is cleared: one ask
  assert.equal(plan.state.phase, 'waiting');
  assert.equal(sent.length, 0);
  fire();
  assert.deepEqual(sent.map(noAsk), [{ type: 'routines', action: 'compile', gen: 'sweep', params: { secs: 6 }, req: 1 }]);
  assert.equal(plan.state.phase, 'compiling');
});

test('the newest ask\'s answer is shown with the parameters it was sent with, not the form\'s now', () => {
  const { plan, fire } = rig();
  plan.edit('sweep', { secs: 5 });
  fire();
  plan.edit('sweep', { secs: 9 }); // an edit while it compiles: waiting again
  plan.message(answer(1)); // the first ask's answer: the form moved on, it is not shown (and it is not "ready")
  assert.equal(plan.state.shown, null);
  assert.equal(plan.state.phase, 'waiting');
  fire(); // the edit's own ask
  plan.message(answer(2));
  assert.deepEqual(plan.state.shown, { gen: 'sweep', params: { secs: 9 }, data });
  assert.equal(plan.state.phase, 'ready');
});

test('a superseded ask is no answer; a progress word of an older ask is dropped; a newer one is shown', () => {
  const { plan, fire } = rig();
  plan.edit('sweep', {});
  fire();
  plan.message({ type: 'routines', action: 'progress', req: 1, stage: 'walking', fraction: 0.5 });
  assert.equal(plan.state.fraction, 0.5);
  plan.message({ type: 'routines', action: 'progress', req: 7, stage: 'old', fraction: 0.1 });
  assert.equal(plan.state.fraction, 0.5);
  plan.message({ type: 'routines', action: 'superseded', req: 1, ok: false, error: 'a newer compile took its place' });
  assert.equal(plan.state.phase, 'compiling');
});

test('a refused compile is a failed form in the page\'s words, never the host\'s, and nothing to save', () => {
  const { plan, fire } = rig();
  plan.edit('sweep', {});
  fire();
  plan.message(answer(1, { ok: false, data: undefined, error: 'sweep: components: want at least 1 row' }));
  assert.deepEqual([plan.state.phase, plan.state.error, plan.state.shown], ['failed', 'Not possible: change a value', null]);
});

test('an interrupted compile is asked again once; the second interruption is shown', () => {
  const { plan, sent, fire } = rig();
  plan.edit('sweep', {});
  fire();
  plan.message({ type: 'routines', action: 'interrupted', req: 1, ok: false, error: 'a Stop passed it' });
  assert.equal(sent.length, 2);
  assert.equal(sent[1].req, 2);
  plan.message({ type: 'routines', action: 'interrupted', req: 2, ok: false, error: 'a Stop passed it again' });
  assert.deepEqual([plan.state.phase, plan.state.error], ['failed', 'Stopped']);
});

test('a reply of save or delete ends its ask whatever the form says', () => {
  const { plan } = rig();
  inflight.begin('routines.save', {}, 1);
  assert.equal(inflight.asking('routines.save'), true);
  plan.message({ type: 'routines', action: 'saved', id: 'cli-3', ok: true, data: { name: 'w', id: 'x' } });
  assert.equal(inflight.asking('routines.save'), false);
});

test('a new session forgets what was asked: a late answer shows nothing', () => {
  const { plan, fire } = rig();
  plan.edit('sweep', {});
  fire();
  plan.forget();
  plan.message(answer(1));
  assert.deepEqual([plan.state.phase, plan.state.shown], ['idle', null]);
});
