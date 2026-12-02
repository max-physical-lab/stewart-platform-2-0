// Every calibration verb (the host's calrun rows, tests/verb_rows.json) either has a page sender in web/control or says why it has none
// (its summary: "No page control sends it", the CLI it is run from). A sender is derived from the source: a cmd.run(send, 'calrun', 'ACTION'
// call, or the bind key 'calrun.ACTION' (the gate's lock key) or the widget's id. A row with neither and no reason is a silent verb: the
// operator can neither press it nor learn why not (issue #193: step.run, board.record, record, skip.watch). Scoped to calrun: the other
// families are sent through the page's own keys, which this check does not read.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { VERB_ROWS } from './control_rows.mjs';

const ROOT = new URL('..', import.meta.url).pathname;
function sourceOf(dir) {
  return readdirSync(join(ROOT, dir), { recursive: true }).filter((f) => f.endsWith('.js'))
    .map((f) => readFileSync(join(ROOT, dir, f), 'utf8')).join('\n');
}
const SRC = sourceOf('web/control');
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const sends = (action) => new RegExp(`cmd\\.run\\(\\s*send,\\s*'calrun',\\s*'${esc(action)}'`).test(SRC)
  || SRC.includes(`'calrun.${action}'`);
const calrun = VERB_ROWS.filter((r) => r.type === 'calrun');

test('every calibration verb has a page sender or a summary that says none is sent', () => {
  const silent = calrun.filter((r) => !sends(r.action) && !/no page control/i.test(r.summary ?? '')).map((r) => r.action);
  assert.deepEqual(silent, [], `calibration verbs with neither a page sender nor a reason: ${silent.join(', ')}`);
});

test('the derivation finds the senders it should (a sanity check on the source reading)', () => {
  for (const a of ['lens.record', 'fit', 'vision.apply', 'trim', 'zero.apply']) assert.equal(sends(a), true, `${a} has a page sender`);
  for (const a of ['record', 'step.run', 'board.record', 'skip.watch']) assert.equal(sends(a), false, `${a} has none`);
});
