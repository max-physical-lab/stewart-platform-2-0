// The GUI half of the verb parity (12 §6, 00-R7): every verb-table row with a widget (tests/fixtures/verbs.json, kept equal
// to host/verbtable.py by tests/test_verbs_parity.py) has exactly one control in web/control/ tagged data-verb="type.action"
// with data-widget equal to the row's widget, and every tag names a row. The tags are literals (ui.js tag(node, verb,
// widget), or 'data-verb': …, 'data-widget': … in an el() call), so the page's sources are read, not built.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';

const root = new URL('../web/control/', import.meta.url).pathname;
const rows = JSON.parse(readFileSync(new URL('./fixtures/verbs.json', import.meta.url), 'utf8'));
// web/control/calibrate is checked against the §3.5 catalog by control_calibrate.test.mjs until P3.5 puts its rows in the fixture
const files = (d) => readdirSync(d).filter((n) => n !== 'calibrate').flatMap((n) => (statSync(join(d, n)).isDirectory() ? files(join(d, n)) : n.endsWith('.js') ? [join(d, n)] : []));
const PAIR = /'data-verb': '([\w.]+)', 'data-widget': '([\w.]+)'/g;
const TAG = /\btag\([^\n]*?, '([\w.]+)', '([\w.]+)'\)/g;

// [{verb, widget, file}] tagged in the sources
function tags() {
  const out = [];
  for (const f of files(root)) {
    const text = readFileSync(f, 'utf8');
    for (const re of [PAIR, TAG]) for (const m of text.matchAll(re)) out.push({ verb: m[1], widget: m[2], file: f.slice(root.length) });
  }
  return out;
}

// the parity's errors (empty: the page and the table agree)
export function errors(table, found) {
  const errs = [];
  for (const r of table) {
    const at = found.filter((t) => t.verb === r.verb);
    if (at.length !== 1) errs.push(`${r.verb}: ${at.length} controls tagged (${at.map((t) => t.file).join(', ') || 'none'}), want 1`);
    else if (at[0].widget !== r.widget) errs.push(`${r.verb}: widget ${at[0].widget}, the table says ${r.widget}`);
  }
  for (const t of found) if (!table.some((r) => r.verb === t.verb)) errs.push(`${t.file}: data-verb ${t.verb} is no row with a widget`);
  return errs;
}

test('every row with a widget has exactly one tagged control, and every tag is a row', () => {
  assert.deepEqual(errors(rows, tags()), []);
});

test('the check fails a row with no control, a second control, a wrong widget and a tag with no row', () => {
  const found = tags();
  assert.match(errors([...rows, { verb: 'sim.nothing', widget: 'nowhere.x' }], found).join(), /sim\.nothing: 0 controls/);
  assert.match(errors(rows, [...found, { verb: 'move', widget: 'move.go', file: 'x.js' }]).join(), /move: 2 controls/);
  assert.match(errors(rows.map((r) => (r.verb === 'move' ? { ...r, widget: 'move.other' } : r)), found).join(), /move: widget move\.go/);
  assert.match(errors(rows.filter((r) => r.verb !== 'move'), found).join(), /data-verb move is no row/);
});
