// The Pose · Cranks panel (web/control/panels/timeline.js): the cranks view turns the host's q into the pages' θ only once hello has
// brought both the crank limits (the sense) and restDeg. Before that (or from a hello missing either) the cells stay unknown —
// never an angle from a guessed all-+1 sense and rest 0 (#1677).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
globalThis.ResizeObserver = class { observe() {} disconnect() {} }; // no size: the charts never draw, the cells still update
globalThis.MutationObserver = class { observe() {} disconnect() {} }; // the tokens cache watches the theme (hwc tokens.js)
globalThis.requestAnimationFrame = () => 0;
globalThis.cancelAnimationFrame = () => {};
const { timelinePanel } = await import('../web/control/panels/timeline.js');
const { makeFeed } = await import('hwc/control/chart/timechart.js');
const { num } = await import('hwc/control/ui.js');

const LIM = [{ min: -30, max: 60 }, { min: -60, max: 30 }];
const LIMITS = [...LIM, ...LIM, ...LIM]; // hello.crank's shape: odd legs mirrored (crankSense: sign −1)

function build() {
  let registered = null;
  const panel = timelinePanel({ add: (spec) => { registered = spec; } }, makeFeed());
  const vals = registered.body[0];
  const cranks = [...registered.head[1].querySelectorAll('*')].find((n) => n.textContent === 'Cranks');
  cranks.dispatchEvent(new MouseEvent('click', { bubbles: true })); // the Pose|Cranks toggle, as a press
  const cells = () => [...vals.querySelectorAll('b')].map((b) => b.textContent);
  const sample = { pose: [0, 0, 0, 0, 0, 0], goal: null, q: [0, 0.1, 0, 0, 0, 0], qTarget: [0, 0, 0, 0, 0, 0] };
  return { panel, cells, sample };
}

test('before hello the crank cells are unknown; hello\'s limits without restDeg keep them so; both together give θ', () => {
  const { panel, cells, sample } = build();
  panel.update(sample, null);
  assert.deepEqual(cells(), [num(null, 1), num(null, 1), num(null, 1), num(null, 1), num(null, 1), num(null, 1)],
    'no guessed sense/rest before hello');
  panel.limits(LIMITS, undefined); // a hello with crank limits but no restDeg (web/control/page.js passes m.restDeg as-is)
  panel.update(sample, null);
  assert.ok(cells().every((c) => c === num(null, 1)), 'still unknown without restDeg');
  panel.limits(null, 40); // restDeg alone is not the sense either
  panel.update(sample, null);
  assert.ok(cells().every((c) => c === num(null, 1)), 'still unknown without crank limits');
  panel.limits(LIMITS, 40);
  panel.update(sample, null);
  assert.equal(cells()[0], num(40, 1));
  assert.equal(cells()[1], num(40 + 0.1 * 180 / Math.PI, 1), 'leg 1 mirrored: θ = restDeg − (−1)·q');
});
