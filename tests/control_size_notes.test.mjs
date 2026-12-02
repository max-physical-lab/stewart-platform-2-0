// The line budget (docs/process/README.md, the ≥150-line table): every page file of 150 lines or more (web/control/**/*.js and
// web/look/**/*.css) carries a Size note in its first three lines, and the note's count is the file's, exact to the line (a note that drifts
// fails: the count is read from the file, never kept by hand). A note says "over the 150 target" for a file at 150 or more, "under" for one below it. Issue #192:
// three files over the budget had no note, and the README's count had gone stale.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';

const ROOT = new URL('..', import.meta.url).pathname;
const BUDGET = 150, TOLERANCE = 0;
const NOTE = /^(?:\/\/|\/\*) Size: (\d+) lines, (over|under) the 150 target/;

function files(dir, ext) {
  return readdirSync(join(ROOT, dir), { recursive: true }).filter((f) => f.endsWith(ext)).map((f) => join(dir, f));
}
const PAGE = [...files('web/control', '.js'), ...files('web/look', '.css')];
const linesOf = (f) => readFileSync(join(ROOT, f), 'utf8').split('\n').length - (readFileSync(join(ROOT, f), 'utf8').endsWith('\n') ? 1 : 0);
const noteOf = (f) => {
  const head = readFileSync(join(ROOT, f), 'utf8').split('\n').slice(0, 3);
  for (const l of head) { const m = NOTE.exec(l); if (m) return { n: Number(m[1]), side: m[2] }; }
  return null;
};

test('every page file of 150 lines or more has a Size note in its first three lines', () => {
  const missing = PAGE.filter((f) => linesOf(f) >= BUDGET && noteOf(f) === null);
  assert.deepEqual(missing, [], `no Size note (// Size: N lines, over the 150 target …): ${missing.join(', ')}`);
});

test('each Size note states the file\'s count and the side of the budget it is on', () => {
  for (const f of PAGE) {
    const note = noteOf(f);
    if (note === null) continue;
    const n = linesOf(f);
    assert.ok(Math.abs(note.n - n) <= TOLERANCE, `${f}: the note says ${note.n} lines, the file has ${n}`);
    assert.equal(note.side, n >= BUDGET ? 'over' : 'under', `${f}: the note says ${note.side}, the file is ${n} lines`);
  }
});

test('the guard covers the files it claims: web/control js and web/look css (a count of 11 js and 1 css at or over the budget)', () => {
  const big = PAGE.filter((f) => linesOf(f) >= BUDGET);
  assert.equal(big.filter((f) => f.endsWith('.js')).length, 11);
  assert.equal(big.filter((f) => f.endsWith('.css')).length, 1);
});
