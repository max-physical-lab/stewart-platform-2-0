// design/cli.mjs value sets for --r, --beta, --e.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { range } from '../design/cli.mjs';

test('range: single value, stepped range, list; malformed input refused', () => {
  assert.deepEqual(range('120', 'r'), [120]);
  assert.deepEqual(range('5:15:5', 'e'), [5, 10, 15]);
  assert.deepEqual(range('8.5:9.5:0.5', 'beta'), [8.5, 9, 9.5]);
  assert.deepEqual(range('5,10,20', 'e'), [5, 10, 20]);
  for (const bad of ['', ' ', ':10:2', '1:2', '0x10', '5,,10', '1:0:1', '1:2:0', 'a', '100,100']) {
    assert.throws(() => range(bad, 'r'), /--r/, `"${bad}"`);
  }
});
