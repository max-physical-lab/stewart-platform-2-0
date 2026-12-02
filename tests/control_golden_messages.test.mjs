// The golden table (control_golden_messages.mjs): every control the page has that sends a host message is run once, and the message
// it puts on the wire must deep-equal its row (key presence included). A row with `pin` also needs that call in main.js: a call that
// can run (acorn: not a comment, a string or a dead branch), its whole text, callback arguments included: the closure the page's own
// wiring lives in, which the drivers only replay. The table's counts:
// rows whose message is a hand-written literal (viaVerbMsg false) are the Phase 1 checklist (control_golden_sites.test.mjs).
import assert from 'node:assert/strict';
import test from 'node:test';
import { drivers } from './control_golden_drivers.mjs';
import { GOLDEN } from './control_golden_messages.mjs';
import { callRuns } from './control_golden_code.mjs';
import { inflight } from '../web/control/proto/inflight.js';

test('the table: ids are unique, each has a driver, and each row is classified', () => {
  const ids = GOLDEN.map((r) => r.id);
  assert.equal(new Set(ids).size, ids.length, 'duplicate id');
  assert.deepEqual(ids.filter((id) => !drivers[id]), [], 'a row with no driver');
  assert.deepEqual(Object.keys(drivers).filter((id) => !ids.includes(id)), [], 'a driver with no row');
  for (const r of GOLDEN) assert.equal(typeof r.viaVerbMsg, 'boolean', `${r.id}: viaVerbMsg`);
});

for (const row of GOLDEN) {
  test(`${row.control} · ${row.trigger}`, () => {
    inflight.clear(); // each row is a trigger on a fresh page (a hello between two rows would have cleared it)
    if (row.pin) assert.ok(callRuns('main.js', row.pin), `main.js has no call that can run: ${row.pin}`);
    assert.deepEqual(drivers[row.id](), row.messages);
  });
}

test('the Phase 1 checklist: no hand-written row is left (every message goes through verbMsg, proto/cmd.js)', () => {
  const raw = GOLDEN.filter((r) => !r.viaVerbMsg);
  console.log(`rows ${GOLDEN.length}, verbMsg rows ${GOLDEN.length - raw.length}, hand-written rows ${raw.length}`);
  assert.deepEqual(raw.map((r) => r.id), []);
});
