// The ghost opacity has one owner: web/shared/inspect.js (GHOST). The control page's ghost toggle and the shared inspection's default
// read it; no copy of the literal is left in either module (a copy would drift from the other).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { GHOST } from '../web/shared/inspect.js';

const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');

test('the ghost opacity is GHOST in the shared inspection', () => {
  assert.equal(GHOST, 0.12);
});

test('no page copy of the ghost opacity: the literal is written once, in web/shared/inspect.js', () => {
  assert.equal(src('../web/shared/inspect.js').match(/0\.12/g)?.length ?? 0, 1);
  assert.doesNotMatch(src('../web/control/showparts.js'), /0\.12/);
  assert.match(src('../web/control/showparts.js'), /import \{ GHOST \} from '\.\.\/shared\/inspect\.js';/);
});
