// The golden table (control_golden_messages.mjs): every control the page has that sends a host message is run once, and the message
// it puts on the wire must deep-equal its row (key presence included). A row with `pin` also needs that call in web/control/page.js: a call that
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

// `ask` (web/control/proto/cmd.js: the sequence of each ask, a positive int, added to every message cmd.run sends; the host echoes it in a refusal).
// It is the one field the table does not pin by value: a verbMsg row must carry it (every verb path goes through cmd.run), its value is
// checked as a positive int and then taken off, so the rows still pin every other field exactly (an additive field: no row changes).
// Which rows' messages carry no ask: a builder-only row (its control is the bench builder's own function: built, never sent) and the
// disturb hand's rows (web/control/disturb/gmodel.js sendBuilt: a continuous hand with no per-message answer, web/control/proto/cmd.js header), except the two
// disturb rows the card sends through cmd.run (end all, a chip's remove), which carry one. Every other row is sent through cmd.run.
const DISTURB_CMD_RUN = new Set(['disturb.off', 'disturb.pin']);
const noAskRow = (row) => row.control.includes('(bench builder)') || (row.id.startsWith('disturb.') && !DISTURB_CMD_RUN.has(row.id));
function withoutAsk(row, msgs) {
  return msgs.map((m) => {
    if (noAskRow(row)) {
      assert.equal('ask' in m, false, `${row.id}: a message not sent by cmd.run carries no ask`);
      return m;
    }
    assert.ok(Number.isInteger(m.ask) && m.ask >= 1, `${row.id}: ask must be a positive int, got ${JSON.stringify(m.ask)}`);
    const { ask: _ask, ...rest } = m;
    return rest;
  });
}

for (const row of GOLDEN) {
  test(`${row.control} · ${row.trigger}`, () => {
    inflight.clear(); // each row is a trigger on a fresh page (a hello between two rows would have cleared it)
    if (row.pin) assert.ok(callRuns('page.js', row.pin), `page.js has no call that can run: ${row.pin}`);
    assert.deepEqual(withoutAsk(row, drivers[row.id]()), row.messages);
  });
}

test('the Phase 1 checklist: no hand-written row is left (every message goes through verbMsg, proto/cmd.js)', () => {
  const raw = GOLDEN.filter((r) => !r.viaVerbMsg);
  console.log(`rows ${GOLDEN.length}, verbMsg rows ${GOLDEN.length - raw.length}, hand-written rows ${raw.length}`);
  assert.deepEqual(raw.map((r) => r.id), []);
});
