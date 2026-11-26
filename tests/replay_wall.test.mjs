// The replay scene's wall (web/replay/wall.js): a run without one (a script, a ball) takes the previous run's wall mesh away.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { showWall } from '../web/replay/wall.js';

test('no wall: the old mesh leaves the scene, is disposed, and nothing is left', () => {
  const log = [];
  const old = { traverse: (f) => f({ geometry: { dispose: () => log.push('g') }, material: { dispose: () => log.push('m') } }) };
  const scene = { remove: (o) => log.push(o === old ? 'removed' : 'other') };
  assert.equal(showWall({ THREE: {}, scene, render: () => log.push('render') }, {}, null, old), null);
  assert.deepEqual(log, ['removed', 'g', 'm', 'render']);
});

test('no wall and none before: nothing to remove, still null', () => {
  assert.equal(showWall({ THREE: {}, scene: {}, render: () => {} }, {}, undefined, null), null);
});
