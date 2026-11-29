// The Calibrate workspace's controls against the calibration verb catalog (docs/unify-plan/12-verb-catalog.md §3.5, 00-R7): every
// data-verb tag in web/control/calibrate/ names a catalog row, and its widget matches the row's widget column with the placeholders
// read as patterns (<leg> a digit, ± + or -, <source> manual|board|skip, any other <…> a slug). Every verb the skeleton owes (OWED)
// has a tag. Static, like control_verbs.test.mjs: the tags are literals, or template literals whose ${…} read as a digit here.
// control_verbs.test.mjs leaves this folder out until P3.5 puts its rows in tests/fixtures/verbs.json.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';

const CATALOG = new URL('../docs/unify-plan/12-verb-catalog.md', import.meta.url);
const DIR = new URL('../web/control/calibrate/', import.meta.url).pathname;
// the verbs the workspace owes now: the host's table has them (verbtable.py); cal.next, calrun.step.run, calrun.record wait for P3.5c and P3.7
const OWED = ['cal.status', 'cal.history', 'cal.diff', 'calrun.current', 'calrun.zero.apply', 'calrun.signoff', 'calrun.trim',
  'calrun.restore', 'calrun.fit', 'calrun.lens.record'];
const TAG = /'(cal(?:run)?\.[\w.]+)',\s*(?:`([^`]*)`|'([^']*)')/g;

const norm = (w) => w.replace(/\$\{[^}]*\}/g, '0');
const PH = { '±': '[+-]', '<leg>': '\\d', '<source>': '(?:manual|board|skip)' };
const pattern = (w) => new RegExp('^' + w.split(/(<\w+>|±)/).map((p) => PH[p] ?? (/^<\w+>$/.test(p) ? '[\\w-]+' :
  p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))).join('') + '$');

// [{verb, widget}] of the catalog's cal and calrun rows; the widget is the row's first backticked cal- token
export function catalog() {
  const out = [];
  for (const line of readFileSync(CATALOG, 'utf8').split('\n')) {
    const m = line.match(/^\| `(cal(?:run)?\.[\w.]+)` \|(.*)$/);
    if (!m) continue;
    const w = m[2].match(/`(cal-[^`]+)`/);
    out.push({ verb: m[1], widget: w ? w[1] : null });
  }
  return out;
}

// [{verb, widget, file}] tagged in web/control/calibrate/
export function tags() {
  const out = [];
  for (const n of readdirSync(DIR).filter((f) => f.endsWith('.js'))) {
    for (const m of readFileSync(join(DIR, n), 'utf8').matchAll(TAG)) out.push({ verb: m[1], widget: norm(m[2] ?? m[3]), file: n });
  }
  return out;
}

// the check's errors (empty: the controls and the catalog agree)
export function errors(rows, found, owed = OWED) {
  const errs = [];
  for (const t of found) {
    const row = rows.find((r) => r.verb === t.verb);
    if (!row) errs.push(`${t.file}: ${t.verb} is no catalog row`);
    else if (!row.widget || !pattern(row.widget).test(t.widget)) errs.push(`${t.file}: ${t.verb} widget ${t.widget}, the catalog says ${row.widget}`);
  }
  for (const v of owed) if (!found.some((t) => t.verb === v)) errs.push(`${v}: no control tagged`);
  return errs;
}

test('every owed verb is a catalog row', () => {
  const rows = catalog();
  assert.deepEqual(OWED.filter((v) => !rows.some((r) => r.verb === v)), []);
});

test('every calibrate control names a catalog row and its widget, and every owed verb has one', () => {
  assert.deepEqual(errors(catalog(), tags()), []);
});

test('the check fails an unknown verb, a wrong widget and a missing owed verb', () => {
  const rows = catalog(), found = tags();
  assert.match(errors(rows, [...found, { verb: 'cal.nothing', widget: 'cal-x', file: 'x.js' }]).join(), /cal\.nothing is no catalog row/);
  assert.match(errors(rows, found.map((t) => (t.verb === 'cal.status' ? { ...t, widget: 'cal-wrong' } : t))).join(), /cal\.status widget cal-wrong/);
  assert.match(errors(rows, found.filter((t) => t.verb !== 'cal.diff')).join(), /cal\.diff: no control tagged/);
});

test('the placeholders read as the catalog means them', () => {
  assert.ok(pattern('cal-trim-<leg>±').test('cal-trim-3-') && !pattern('cal-trim-<leg>±').test('cal-trim-x+'));
  assert.ok(pattern('cal-zero-apply-<source>').test('cal-zero-apply-manual') && !pattern('cal-zero-apply-<source>').test('cal-zero-apply-x'));
  assert.equal(norm('cal-trim-${i}+'), 'cal-trim-0+');
});
