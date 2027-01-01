// This page's drag wiring (web/control/page.js). The agreeing itself (hwc/control/sync.js) is tested in hw-console.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

test('the plate drag streams every pointer pose itself, before follow(): no Stream send gated on follow()/set() standing', () => {
  // follow(p, sent) marks the drag's own sends: target.js streams them no more, so a drag that streams only when
  // follow(p) is ok would stop streaming sure poses. The contract: stream(p) first, its `sent` passed to follow.
  const main = readFileSync(new URL('../web/control/page.js', import.meta.url), 'utf8');
  assert.doesNotMatch(main, /(follow|set)\([^)]*\)\.ok/, 'a Stream send gated on follow()/set() .ok');
  assert.match(main, /pose\.follow\(p, modeOf\(\) === 'stream' && stream\(p\)\)/); // onDrag: streamed, then followed
});
