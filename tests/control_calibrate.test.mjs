// The Calibrate workspace's owed verbs: each has a tag in web/control/calibrate/, and every tag there names a row of the
// verb table (tests/fixtures/verbs.json). The widgets themselves are checked by control_verbs.test.mjs over all
// of web/control/; the negative case here runs a wrong widget through that same check.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { tagsIn, unreadable, widgetErrors } from './control_tags.mjs';

const DIR = fileURLToPath(new URL('../web/control/calibrate/', import.meta.url));
// the verbs the workspace owes now (each is a table row; cal.next, calrun STEP.run and calrun.record have rows too, not owed yet)
const OWED = ['cal.status', 'cal.history', 'cal.diff', 'calrun.current', 'calrun.zero.apply', 'calrun.trim',
  'calrun.restore', 'calrun.fit', 'calrun.lens.record'];
const rows = JSON.parse(readFileSync(fileURLToPath(new URL('./fixtures/verbs.json', import.meta.url)), 'utf8'))
  .filter((r) => /^cal(run)?\./.test(r.verb));

// the check's errors (empty: the workspace's tags name table rows and every owed verb has one)
export function errors(table, found, owed = OWED) {
  const errs = [];
  for (const t of found) {
    if (t.verb === '?') errs.push(unreadable(t));
    else if (!table.some((r) => r.verb === t.verb)) errs.push(`${t.file}: ${t.verb} is no table row`);
  }
  for (const v of owed) if (!found.some((t) => t.verb === v)) errs.push(`${v}: no control tagged`);
  return errs;
}

test('every owed verb is a table row', () => {
  assert.deepEqual(OWED.filter((v) => !rows.some((r) => r.verb === v)), []);
});

test('every calibrate control names a table row, and every owed verb has a control', () => {
  assert.deepEqual(errors(rows, tagsIn(DIR)), []);
});

test('the check fails an unknown verb, a missing owed verb and a wrong widget', () => {
  const found = tagsIn(DIR);
  assert.match(errors(rows, [...found, { verb: 'cal.nothing', widget: 'cal-x', file: 'x.js' }]).join(), /cal\.nothing is no table row/);
  assert.match(errors(rows, found.filter((t) => t.verb !== 'cal.diff')).join(), /cal\.diff: no control tagged/);
  assert.match(widgetErrors(rows, [{ verb: 'calrun.current', widget: 'cal-wrong', file: 'legs.js' }]).join(), /calrun\.current: widget cal-wrong/);
});
