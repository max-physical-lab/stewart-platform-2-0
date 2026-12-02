// The Phase 1 checklist, asserted (the rows are in control_golden_messages.mjs; their drivers in control_golden_drivers.mjs).
// A candidate is a line of web/control that builds a host message: an object literal with a `type` key, or a builder named
// …Msg / command. Every candidate needs a row whose site is that line, or an EXCLUDED entry that says why it is not on the wire.
// A site is "file > needle": the needle is a code fragment, found on exactly one code line (comments do not count).
import assert from 'node:assert/strict';
import test from 'node:test';
import { GOLDEN } from './control_golden_messages.mjs';
import { codeFile, controlFiles, hits } from './control_golden_code.mjs';

// the candidates that are not a message on the wire (each with its reason); `dead`: a builder that must have no production caller
const EXCLUDED = [
  { file: 'disturb/gtarget.js', needle: 'const head = (T, profile)', why: 'a helper: the builders that spread it are the sites (start, tap, hold, loop, noise)' },
  { file: 'disturb/gmodel.js', needle: 'export const copyText', why: 'the clipboard text of the last hit (Copy): never sent to the host' },
  { file: 'loader.js', needle: "seen.observe({ type: 'resource' })", why: 'a PerformanceObserver option, not a host message' },
  { file: 'verbmsg.js', needle: 'export function verbMsg(', why: 'the generic builder: every viaVerbMsg row goes through it (through sendVerb)' },
  { file: 'verbmsg.js', needle: 'const msg = { type: row.type', why: 'the literal inside verbMsg (the generic builder above)' },
  { file: 'bench/legs.js', needle: 'export function trimMsg(', dead: 'trimMsg', why: 'no production caller (tests/control_bench.test.mjs only): reported, not deleted' },
  { file: 'bench/legs.js', needle: 'export function currentMsg(', dead: 'currentMsg', why: 'no production caller (tests/control_bench.test.mjs only): reported, not deleted' },
];

// a message-building line: an object literal with a `type` key, or a `…Msg` / `command` builder
const LITERAL = /\btype:\s*['"`\w]/;
const BUILDER = /^\s*(export\s+)?(const|function)\s+\w*(Msg|command)\b/;
const candidates = controlFiles().flatMap((rel) => codeFile(rel).split('\n')
  .map((text, i) => ({ rel, n: i + 1, text }))
  .filter((l) => LITERAL.test(l.text) || BUILDER.test(l.text)));

// a site "file > needle" (split at the first " > ", so a needle may hold anything but that)
const sitesOf = (row) => [row.site].flat().map((s) => {
  const k = s.indexOf(' > ');
  return { row: row.id, file: s.slice(0, k), needle: s.slice(k + 3) };
});
const SITES = GOLDEN.flatMap(sitesOf);

test('every row site is a code fragment on exactly one line of its file', () => {
  for (const s of SITES) {
    const h = hits(s.file, s.needle);
    assert.equal(h.length, 1, `${s.row}: "${s.file} > ${s.needle}" is on ${h.length} code lines`);
  }
});

test('every message-building line of web/control has a row, or an excluded entry with its reason', () => {
  const uncovered = candidates
    .filter((c) => !SITES.some((s) => s.file === c.rel && c.text.includes(s.needle))
      && !EXCLUDED.some((e) => e.file === c.rel && c.text.includes(e.needle)))
    .map((c) => `${c.rel}:${c.n}: ${c.text.trim()}`);
  assert.deepEqual(uncovered, []);
});

test('every excluded entry matches exactly one candidate, so a stale one fails', () => {
  for (const e of EXCLUDED) {
    const n = candidates.filter((c) => c.rel === e.file && c.text.includes(e.needle)).length;
    assert.equal(n, 1, `${e.file} > ${e.needle}: ${n} candidates`);
  }
});

test('a dead builder has no production caller (its name in web/control outside its definition)', () => {
  for (const e of EXCLUDED.filter((x) => x.dead)) {
    const callers = controlFiles().flatMap((rel) => codeFile(rel).split('\n')
      .filter((l) => new RegExp(`\\b${e.dead}\\(`).test(l) && !l.includes(`function ${e.dead}(`))
      .map(() => rel));
    assert.deepEqual(callers, [], `${e.dead} has production callers`);
  }
});

test('the checklist counts: candidates, rows, sites', () => {
  const rows = GOLDEN.filter((r) => !r.viaVerbMsg).length;
  const sites = new Set(SITES.map((s) => `${s.file} > ${s.needle}`)).size;
  console.log(`candidates ${candidates.length} (excluded ${EXCLUDED.length}), rows with a hand-written site ${rows}, distinct sites ${sites}`);
  assert.ok(candidates.length > 0 && rows > 0 && sites > 0);
});
