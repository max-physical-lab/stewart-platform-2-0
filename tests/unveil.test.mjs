// web/shared/unveil.js: no page paints the model before a pose is drawn (the file holds the parts where the CAD left them).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { unveilOnFirstPose } from '../web/shared/unveil.js';

for (const way of ['place', 'show']) {
  test(`the canvas is hidden until ${way}() has drawn a pose, and the call goes through`, () => {
    const canvas = { style: { visibility: '' } }, seen = [];
    const handle = { place: (...a) => seen.push(['place', canvas.style.visibility, ...a]), show: (...a) => seen.push(['show', canvas.style.visibility, ...a]) };
    const drawn = unveilOnFirstPose(handle, canvas);
    assert.equal(drawn, handle); // the pages that hold hwc's own handle (the replay page) are covered too
    assert.equal(canvas.style.visibility, 'hidden');
    drawn[way]('q', 'base');
    assert.deepEqual(seen, [[way, 'hidden', 'q', 'base']]);
    assert.equal(canvas.style.visibility, '');
  });
}

test('a pose that cannot be drawn leaves the canvas hidden', () => {
  const canvas = { style: { visibility: '' } };
  const drawn = unveilOnFirstPose({ place: () => { throw new Error('robot part missing'); }, show: () => {} }, canvas);
  assert.throws(() => drawn.place(), /missing/);
  assert.equal(canvas.style.visibility, 'hidden');
});
