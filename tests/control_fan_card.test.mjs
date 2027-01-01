// This machine's Fan verb rows (the host's hello.verbs). The Fan card is tested in hw-console.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { setVerbs, rowOf } from 'hwc/control/verbmsg.js';

test('the rows: fan.set takes a level 0-1 (any power state, the lease), fan.get is a free read; both are on the platform rig', () => {
  setVerbs(JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8')));
  const set = rowOf('fan', 'set'), get = rowOf('fan', 'get');
  assert.ok(set && get);
  assert.deepEqual([set.lease, get.lease, set.power, get.power, set.drives], ['lease', 'free', 'any', 'any', false]);
  assert.deepEqual(set.bounds.level, [0, 1]);
});
