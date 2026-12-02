// The Phase 1 checklist, asserted (the rows are in control_golden_messages.mjs; their drivers in control_golden_drivers.mjs).
// A candidate is a line of web/control where a wire message is built or sent, found on acorn's AST (control_golden_code.mjs
// candidateLines): a call to send, sendVerb, out, act, sim, command, verbMsg or cmd.run (the card's own, or a helper's: a
// button that presses one counts); an object literal with a `type` key (a plain, quoted, shorthand or computed key); an assignment
// to `.type`; a JSON.parse, Object.fromEntries or Object.assign that spells `type`. Every candidate needs a row whose site is on
// its line, or an EXCLUDED entry with its reason (at least 40 characters). A site is "file > needle": a code fragment, found on
// exactly one code line (comments do not count).
import assert from 'node:assert/strict';
import test from 'node:test';
import { GOLDEN } from './control_golden_messages.mjs';
import { candidateLines, codeFile, controlFiles, hits } from './control_golden_code.mjs';

// the candidates that are not a message on the wire (each with its reason); `dead`: a builder that must have no production caller
const EXCLUDED = [
  { file: "bench/legs.js", needle: "return verbMsg(row, { target: theta", why: "the body of moveMsg: the rows name moveMsg, so the wire is checked there" },
  { file: "disturb/gesture.js", needle: "if (queued) { ctx.send(streamMsg(queued))", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gesture.js", needle: "if (press?.streaming) { press.streaming = false; ctx.send(endMsg())", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gesture.js", needle: "if (p?.streaming && send && queued) ctx.send(streamMsg(queued))", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gesture.js", needle: "ctx.send(holdMsg(p.T", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gesture.js", needle: "ctx.send(loopMsg(p.T", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gesture.js", needle: "ctx.send(startMsg(p.T", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gesture.js", needle: "if (p.last && !p.loop) ctx.send(streamMsg(p.last))", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gesture.js", needle: "ctx.send(noiseMsg(p.T", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gesture.js", needle: "ctx.send(tapMsg(p.T", why: "a call of a builder in disturb/gtarget.js or gmodel.js: the builder row checks the wire" },
  { file: "disturb/gweight.js", needle: "ctx.send(weightMsg(on.xy, kept))", why: "a call of weightMsg in gweight.js: the disturb.weight row checks the wire" },
  { file: "lease.js", needle: "    send(m);", why: "the send of the message takeMsg built: the lease rows name takeMsg" },
  { file: "panels/legs.js", needle: "send(build());", why: "the attempt helper runs the builder it is given: each legs row names its builder" },
  { file: 'verbmsg.js', needle: 'const msg = { type: row.type', why: 'the literal inside verbMsg (the generic builder above)' },
  { file: 'bench/legs.js', needle: 'return verbMsg(row, { leg, deg })', dead: 'trimMsg', why: 'no production caller (tests/control_bench.test.mjs only): reported, not deleted' },
  { file: 'bench/legs.js', needle: 'return verbMsg(row, { ma:', dead: 'currentMsg', why: 'no production caller (tests/control_bench.test.mjs only): reported, not deleted' },
  { file: 'link.js', needle: 'if (!line.send(msg)) onRefused(refusedHere(msg))', why: 'the socket\'s own send: every row\'s wire passes through it; it sends what a row built and builds nothing' },
  { file: 'proto/cmd.js', needle: 'return verbMsg(rowOf(type, action), values)', why: 'the one builder of a verb row (cmd.run\'s build): every viaVerbMsg row passes through it' },
  { file: 'proto/cmd.js', needle: 'send(msg);', why: 'the send cmd.run hands the built message to: the caller\'s link.send (the rows above), builds nothing itself' },
  { file: 'target.js', needle: 'else send(q);', why: 'the target\'s place: a pose posted to the host\'s HTTP route (question), not the link\'s socket (the table header says so)' },
  { file: 'calibrate/vision.js', needle: 'URL.createObjectURL(new Blob([text], { type }))', why: 'the download link of a recording: a Blob type for a saved file, nothing goes to the host' },
];

const SITES = GOLDEN.flatMap((row) => [row.site].flat().map((s) => {
  const k = s.indexOf(' > ');
  return { row: row.id, file: s.slice(0, k), needle: s.slice(k + 3) };
}));
// every candidate line of web/control, with its text (comments blanked: a needle is found in code)
const candidates = controlFiles().flatMap((rel) => {
  const code = codeFile(rel).split('\n');
  return [...candidateLines(rel)].sort((a, b) => a - b).map((n) => ({ rel, n, text: code[n - 1] }));
});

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

test('every excluded entry matches exactly one candidate, and says why in 40 characters or more, so a stale one fails', () => {
  for (const e of EXCLUDED) {
    const n = candidates.filter((c) => c.rel === e.file && c.text.includes(e.needle)).length;
    assert.equal(n, 1, `${e.file} > ${e.needle}: ${n} candidates`);
    assert.ok(e.why.length >= 40, `${e.needle}: the reason is too short`);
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
  const rows = GOLDEN.filter((r) => !r.viaVerbMsg).length; // hand-written rows: none (every message goes through proto/cmd.js)
  const sites = new Set(SITES.map((s) => `${s.file} > ${s.needle}`)).size;
  console.log(`candidates ${candidates.length} (excluded ${EXCLUDED.length}), rows with a hand-written site ${rows}, distinct sites ${sites}`);
  assert.equal(rows, 0);
  assert.ok(candidates.length > 0 && sites > 0);
});
