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
  { file: "disturb/gmodel.js", needle: "if (send(msg) === false)", why: "the send sendBuilt hands the built message to: a hand's builder built it (cmd.build of its row); a refused build never reaches it" },
  { file: "panels/legs.js", needle: "sent = cmd.run(send, type, action, values, refuse);", why: "the attempt helper sends the command a legs builder (bench/legs.js startCmd, moveCmd, pauseCmd) returns: each legs row names that builder" },
  { file: 'panels/recorder.js', needle: "cmd.run(send, 'rec', 'start'", why: "the Recorder window's Record button (bindLock rec.start): its message is the verb row's, end to end in tests/test_session_rec.py" },
  { file: 'panels/recorder.js', needle: "cmd.run(send, 'rec', 'end'", why: "the Recorder window's End recording button (bindLock rec.end): its message is the verb row's, end to end in tests/test_session_rec.py" },
  { file: 'panels/recorder.js', needle: "cmd.run(send, 'runs', 'list'", why: "the Recorder window's Refresh button (bindLock runs.list; a recorded message and a reconnect press it): the verb row's own message" },
  { file: 'panels/recorder.js', needle: "cmd.run(send, 'runs', 'delete'", why: "the Recorder window's Delete button (bindLock runs.delete, two presses): the verb row's own message, tested through the hub in tests/test_session_rec.py" },
  { file: 'panels/fan.js', needle: "cmd.run(send, type, action,", why: "the Fan & lamp card's one sender (outputRow, for type fan and light): each row's switch and level slider (<type>.set) and Read (<type>.get), each bindLock'd; the verb row's own message, answered by the emulated G474 end to end in tests/test_fan.py and tests/test_light.py" },
  { file: 'panels/fan.js', needle: "fan: outputRow(send, gate, say, {", why: "the fan row's spec (its `type` names the verb family, not a message): the row's one sender is the cmd.run(send, type, action, ...) above" },
  { file: 'panels/fan.js', needle: "light: outputRow(send, gate, say, {", why: "the lamp row's spec (its `type` names the verb family, not a message): the row's one sender is the cmd.run(send, type, action, ...) above" },
  { file: 'script/rundata.js', needle: "cmd.run(send, 'runs', 'delete'", why: "the routines page's Delete of a run of this hub (bindLock runs.delete, two presses): the verb row's own message, tested through the hub in tests/test_session_rec.py" },
  { file: 'script/editor.js', needle: "cmd.run(send, 'routines', 'save'", why: "the routines page's Save button (bindLock routines.save): the verb row's own message, saved and read back end to end in tests/test_routine_emu.py and tests/test_realroutines.py" },
  { file: 'script/main.js', needle: 'const send = (m, o) => app.link.send(m, o);', why: "the routines page's line to the host (the link's send, as the Playground's): every command of the page is cmd.run's, built from its verb row; this builds nothing" },
  { file: 'script/main.js', needle: "function listRuns() { cmd.run(send, 'runs', 'list'", why: "the routines page's read of the catalogue (runs list, at each hello and after a recording): the verb row's own message, as the Recorder's Refresh" },
  { file: 'script/compileloop.js', needle: "cmd.run(send, 'routines', 'compile'", why: "the routines page's compile (asked at each pause in editing): the verb row's own message, answered and judged end to end in tests/test_realroutines.py and tests/script_plan.test.mjs" },
  { file: 'script/detail.js', needle: "cmd.run(send, 'routines', 'delete'", why: "the routines page's Delete (bindLock routines.delete, two presses): the verb row's own message, moved to the routines trash end to end in tests/test_realroutines.py" },
  { file: 'verbmsg.js', needle: 'const msg = { type: row.type', why: 'the literal inside verbMsg (the generic builder above)' },
  { file: 'link.js', needle: 'if (line.send(msg)) return true;', why: 'the socket\'s own send: every row\'s wire passes through it; it sends what a row built and builds nothing' },
  { file: 'proto/cmd.js', needle: 'return verbMsg(rowOf(type, action), values)', why: 'the one builder of a verb row (cmd.run\'s build): every viaVerbMsg row passes through it' },
  { file: 'proto/cmd.js', needle: 'sent = send({ ...msg, ask }, { report: reporter == null }) !== false;', why: 'the send cmd.run hands the built message to: the caller\'s link.send (the rows above), builds nothing itself' },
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
  const rows = GOLDEN.filter((r) => !r.viaVerbMsg).length; // hand-written rows: none (every message goes through web/control/proto/cmd.js)
  const sites = new Set(SITES.map((s) => `${s.file} > ${s.needle}`)).size;
  console.log(`candidates ${candidates.length} (excluded ${EXCLUDED.length}), rows with a hand-written site ${rows}, distinct sites ${sites}`);
  assert.equal(rows, 0);
  assert.ok(candidates.length > 0 && sites > 0);
});
