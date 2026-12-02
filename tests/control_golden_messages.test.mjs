// The golden table (control_golden_messages.mjs): every control the page has that sends a host message is run once, and the message
// it puts on the wire must deep-equal its row (key presence included). A row with `pin` also needs that call verbatim in main.js, in
// its code (a comment does not count): the closure the page's own wiring lives in, which the drivers only replay. The table's counts:
// rows whose message is a hand-written literal (viaVerbMsg false) are the Phase 1 checklist (control_golden_sites.test.mjs).
import assert from 'node:assert/strict';
import test from 'node:test';
import { drivers } from './control_golden_drivers.mjs';
import { GOLDEN } from './control_golden_messages.mjs';
import { codeFile } from './control_golden_code.mjs';

const MAIN = codeFile('main.js');

test('the table: ids are unique, each has a driver, and each row is classified', () => {
  const ids = GOLDEN.map((r) => r.id);
  assert.equal(new Set(ids).size, ids.length, 'duplicate id');
  assert.deepEqual(ids.filter((id) => !drivers[id]), [], 'a row with no driver');
  assert.deepEqual(Object.keys(drivers).filter((id) => !ids.includes(id)), [], 'a driver with no row');
  for (const r of GOLDEN) assert.equal(typeof r.viaVerbMsg, 'boolean', `${r.id}: viaVerbMsg`);
});

for (const row of GOLDEN) {
  test(`${row.control} · ${row.trigger}`, () => {
    if (row.pin) assert.ok(MAIN.includes(row.pin), `main.js (code) has no ${row.pin}`);
    assert.deepEqual(drivers[row.id](), row.messages);
  });
}

test('the Phase 1 checklist: hand-written rows (viaVerbMsg false), and the rows that go through verbMsg', () => {
  const raw = GOLDEN.filter((r) => !r.viaVerbMsg);
  const sites = [...new Set(raw.flatMap((r) => [r.site].flat()))].sort();
  console.log(`raw rows ${raw.length}, verbMsg rows ${GOLDEN.length - raw.length}, raw sites ${sites.length}: ${sites.join(' ')}`);
  assert.ok(raw.length > 0);
});
