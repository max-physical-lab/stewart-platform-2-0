// The GUI half of the verb parity: every verb-table row with a widget (tests/fixtures/verbs.json, every row of the table, kept equal to
// host/verbtable.py by tests/test_verbs_parity.py) has a control in web/control/ (calibrate included) tagged data-verb="type.action"
// with data-widget equal to the row's widget, and every tag names a row. A row whose widget is a pattern (<leg>, <source>, ±) may carry
// several tags, each matching it; any other row has exactly one. A row with no widget has no tag. The tags are read from the sources
// (control_tags.mjs).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { isPattern, norm, pattern, tagsIn, tagsOf, unreadable, where, widgetErrors } from './control_tags.mjs';

const root = fileURLToPath(new URL('../web/control/', import.meta.url));
const rows = JSON.parse(readFileSync(fileURLToPath(new URL('./fixtures/verbs.json', import.meta.url)), 'utf8'));
const row = (verb) => rows.find((r) => r.verb === verb);

// the parity's errors (empty: the page and the table agree)
export function errors(table, found) {
  const errs = [];
  for (const r of table) {
    const at = found.filter((t) => t.verb === r.verb);
    if (!r.widget) {
      for (const t of at) errs.push(`${where(t)}: ${r.verb} is tagged but its row has no widget`);
    } else if (!at.length) errs.push(`${r.verb}: 0 controls tagged, want 1`);
    else if (at.length > 1 && !isPattern(r.widget)) errs.push(`${r.verb}: ${at.length} controls tagged (${at.map(where).join(', ')}), want 1`);
  }
  for (const t of found) {
    if (t.verb !== '?' && !table.some((r) => r.verb === t.verb)) errs.push(`${where(t)}: data-verb ${t.verb} is no row of the table`);
  }
  return [...errs, ...widgetErrors(table, found)];
}

test('every row with a widget has its tagged control, and every tag is a row', () => {
  assert.deepEqual(errors(rows, tagsIn(root)), []);
});

test('the check fails a row with no control, a second control, a wrong widget and a tag with no row', () => {
  const found = tagsIn(root);
  assert.match(errors([...rows, { verb: 'sim.nothing', widget: 'nowhere.x' }], found).join(), /sim\.nothing: 0 controls/);
  assert.match(errors(rows, [...found, { verb: 'move', widget: 'move.go', file: 'x.js', line: 1 }]).join(), /move: 2 controls/);
  assert.match(errors(rows.map((r) => (r.verb === 'move' ? { ...r, widget: 'move.other' } : r)), found).join(), /move: widget move\.go/);
  assert.match(errors(rows.filter((r) => r.verb !== 'move'), found).join(), /data-verb move is no row/);
});

test('the check fails a tag on a row with no widget', () => {
  const none = rows.map((r) => (r.verb === 'move' ? { ...r, widget: null } : r));
  assert.match(errors(none, tagsIn(root)).join(), /move is tagged but its row has no widget/);
});

test('a tag the scanner cannot read is an error, never skipped', () => {
  // a regex literal's ' meets the newline: that call is unreadable; the next call is still read
  const broken = tagsOf("tag(n, 'move', /'/g);\ntag(m, 'sim.pause', 'bar.pause');\n", 'x.js');
  assert.deepEqual(broken.map((t) => t.verb), ['?', 'sim.pause']);
  assert.match(errors(rows, broken).join(), new RegExp(unreadable(broken[0]).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  // a non-literal data-verb is unreadable, unless its file is exempt (palette.js lists the table's rows)
  const dyn = "el('li', {'data-verb': verbKey(v), 'data-widget': 'x'});";
  assert.deepEqual(tagsOf(dyn, 'other.js').map((t) => t.verb), ['?']);
  assert.deepEqual(tagsOf(dyn, 'palette.js'), []);
});

test('the placeholders read as the table means them', () => {
  assert.ok(pattern('cal-trim-<leg>±', row('calrun.trim')).test('cal-trim-3-'));
  assert.ok(!pattern('cal-trim-<leg>±', row('calrun.trim')).test('cal-trim-6+'));
  assert.ok(pattern('cal-zero-apply-<source>', row('calrun.zero.apply')).test('cal-zero-apply-landing'));
  assert.ok(!pattern('cal-zero-apply-<source>', row('calrun.zero.apply')).test('cal-zero-apply-board'));
  assert.ok(pattern('cal-fit-<step>', row('calrun.fit')).test('cal-fit-lens'));
  assert.ok(!pattern('cal-fit-<step>', row('calrun.fit')).test('cal-fit-bogus'));
  assert.ok(!pattern('cal-current', row('calrun.current')).test('cal-wrong'));
  assert.equal(norm('cal-trim-${i}+'), 'cal-trim-0+');
});
