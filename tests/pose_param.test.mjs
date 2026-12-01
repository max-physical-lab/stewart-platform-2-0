// The agent page's ?pose= (web/main.js) goes through hwc's numsFromParam: an empty field is a typo and throws, it is
// never read as 0 (Number('') is 0), which would move the plate to another pose.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { numsFromParam } from 'hwc/agent.js';

test('?pose=1,,2,3,4,5 is rejected: an empty field is a typo, not 0', () => {
  assert.throws(() => numsFromParam('1,,2,3,4,5', 'pose'), /pose must be numbers, got 1,,2,3,4,5/);
  assert.deepEqual(numsFromParam('0,0,0,0,0,1.5', 'pose'), [0, 0, 0, 0, 0, 1.5]);
});

test('web/main.js parses ?pose= with numsFromParam (the page runs on import, so the source is what node checks)', () => {
  const src = readFileSync(new URL('../web/main.js', import.meta.url), 'utf8');
  assert.match(src, /numsFromParam\(p\.get\('pose'\), 'pose'\)/);
  assert.doesNotMatch(src, /split\(','\)\.map\(Number\)/);
});
