// The GUI half of the verb parity (12 §6, 00-R7): every verb-table row with a widget (tests/fixtures/verbs.json, kept equal to
// host/verbtable.py by tests/test_verbs_parity.py) has a control in web/control/ (calibrate included) tagged data-verb="type.action"
// with data-widget equal to the row's widget, and every tag names a row. A row whose widget is a pattern (<leg>, <source>, ±) may carry
// several tags, each matching it; any other row has exactly one. The tags are read from the sources (control_tags.mjs).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { isPattern, norm, pattern, tagsIn, widgetErrors } from './control_tags.mjs';

const root = fileURLToPath(new URL('../web/control/', import.meta.url));
const rows = JSON.parse(readFileSync(fileURLToPath(new URL('./fixtures/verbs.json', import.meta.url)), 'utf8'));

// the parity's errors (empty: the page and the table agree)
export function errors(table, found) {
  const errs = [];
  for (const r of table) {
    const at = found.filter((t) => t.verb === r.verb);
    if (!at.length) errs.push(`${r.verb}: 0 controls tagged, want 1`);
    else if (at.length > 1 && !isPattern(r.widget)) errs.push(`${r.verb}: ${at.length} controls tagged (${at.map((t) => t.file).join(', ')}), want 1`);
  }
  for (const t of found) if (!table.some((r) => r.verb === t.verb)) errs.push(`${t.file}: data-verb ${t.verb} is no row with a widget`);
  return [...errs, ...widgetErrors(table, found)];
}

test('every row with a widget has its tagged control, and every tag is a row', () => {
  assert.deepEqual(errors(rows, tagsIn(root)), []);
});

test('the check fails a row with no control, a second control, a wrong widget and a tag with no row', () => {
  const found = tagsIn(root);
  assert.match(errors([...rows, { verb: 'sim.nothing', widget: 'nowhere.x' }], found).join(), /sim\.nothing: 0 controls/);
  assert.match(errors(rows, [...found, { verb: 'move', widget: 'move.go', file: 'x.js' }]).join(), /move: 2 controls/);
  assert.match(errors(rows.map((r) => (r.verb === 'move' ? { ...r, widget: 'move.other' } : r)), found).join(), /move: widget move\.go/);
  assert.match(errors(rows.filter((r) => r.verb !== 'move'), found).join(), /data-verb move is no row/);
});

test('the placeholders read as the table means them', () => {
  assert.ok(pattern('cal-trim-<leg>±').test('cal-trim-3-') && !pattern('cal-trim-<leg>±').test('cal-trim-x+'));
  assert.ok(pattern('cal-zero-apply-<source>').test('cal-zero-apply-manual') && !pattern('cal-zero-apply-<source>').test('cal-zero-apply-x'));
  assert.ok(pattern('cal-fit-<step>').test('cal-fit-lens') && !pattern('cal-current').test('cal-wrong'));
  assert.equal(norm('cal-trim-${i}+'), 'cal-trim-0+');
});
