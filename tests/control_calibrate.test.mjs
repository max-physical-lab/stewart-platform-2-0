// The Calibrate workspace's controls against the host's verb table (host/verbs.py rows, read from a Python child at test time, so the
// table itself is the catalog): every data-verb tag in web/control/calibrate/ names a table row, and where the row declares a widget
// the tag's widget matches it (placeholders read as patterns: <leg> a digit, ± + or -, <source> manual|board|skip, any other <…> a
// slug). Every verb the workspace owes (OWED) has a tag. Static, like control_verbs.test.mjs: the tags are literals, or template
// literals whose ${…} read as a digit here.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';

const ROOT = new URL('../', import.meta.url).pathname;
const DIR = new URL('../web/control/calibrate/', import.meta.url).pathname;
// the verbs the workspace owes now (each is a table row; cal.next, calrun.step.run and calrun.record have rows too, not owed yet)
const OWED = ['cal.status', 'cal.history', 'cal.diff', 'calrun.current', 'calrun.zero.apply', 'calrun.trim',
  'calrun.restore', 'calrun.fit', 'calrun.lens.record'];
const TAG = /'(cal(?:run)?\.[\w.]+)',\s*(?:`([^`]*)`|'([^']*)')/g;

const norm = (w) => w.replace(/\$\{[^}]*\}/g, '0');
const PH = { '±': '[+-]', '<leg>': '\\d', '<source>': '(?:manual|board|skip)' };
const pattern = (w) => new RegExp('^' + w.split(/(<\w+>|±)/).map((p) => PH[p] ?? (/^<\w+>$/.test(p) ? '[\\w-]+' :
  p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))).join('') + '$');

let table = null;
// [{verb, widget}] of the host's calibration rows (verbs.rows(): the names and widgets hello.verbs is built from; widget null: none declared)
export function catalog() {
  if (table === null) {
    const py = 'import json; from host import verbs; print(json.dumps([{"verb": v.name, "widget": v.widget} for v in verbs.rows()]))';
    table = JSON.parse(execFileSync('uv', ['run', 'python', '-c', py], { cwd: ROOT, encoding: 'utf8', timeout: 120000 }));
  }
  return table.filter((r) => /^cal(run)?\./.test(r.verb));
}

// [{verb, widget, file}] tagged in web/control/calibrate/
export function tags() {
  const out = [];
  for (const n of readdirSync(DIR).filter((f) => f.endsWith('.js'))) {
    for (const m of readFileSync(join(DIR, n), 'utf8').matchAll(TAG)) out.push({ verb: m[1], widget: norm(m[2] ?? m[3]), file: n });
  }
  return out;
}

// the check's errors (empty: the controls and the table agree)
export function errors(rows, found, owed = OWED) {
  const errs = [];
  for (const t of found) {
    const row = rows.find((r) => r.verb === t.verb);
    if (!row) errs.push(`${t.file}: ${t.verb} is no table row`);
    else if (row.widget && !pattern(row.widget).test(t.widget)) errs.push(`${t.file}: ${t.verb} widget ${t.widget}, the table says ${row.widget}`);
  }
  for (const v of owed) if (!found.some((t) => t.verb === v)) errs.push(`${v}: no control tagged`);
  return errs;
}

test('every owed verb is a table row', () => {
  const rows = catalog();
  assert.deepEqual(OWED.filter((v) => !rows.some((r) => r.verb === v)), []);
});

test('every calibrate control names a table row and its widget where the row declares one, and every owed verb has a control', () => {
  assert.deepEqual(errors(catalog(), tags()), []);
});

test('the check fails an unknown verb, a wrong widget and a missing owed verb', () => {
  const rows = catalog(), found = tags();
  assert.match(errors(rows, [...found, { verb: 'cal.nothing', widget: 'cal-x', file: 'x.js' }]).join(), /cal\.nothing is no table row/);
  assert.match(errors([{ verb: 'cal.status', widget: 'cal-status' }], [{ verb: 'cal.status', widget: 'cal-wrong', file: 'x.js' }]).join(),
    /cal\.status widget cal-wrong/);
  assert.match(errors(rows, found.filter((t) => t.verb !== 'cal.diff')).join(), /cal\.diff: no control tagged/);
});

test('the placeholders read as the table means them', () => {
  assert.ok(pattern('cal-trim-<leg>±').test('cal-trim-3-') && !pattern('cal-trim-<leg>±').test('cal-trim-x+'));
  assert.ok(pattern('cal-zero-apply-<source>').test('cal-zero-apply-manual') && !pattern('cal-zero-apply-<source>').test('cal-zero-apply-x'));
  assert.equal(norm('cal-trim-${i}+'), 'cal-trim-0+');
});
