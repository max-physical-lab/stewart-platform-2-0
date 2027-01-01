// The drives panel's meters (web/control/panels/drives.js) on the kit's meter: an unknown load is an empty fill and the dash (never
// NaN%); a load past the planner's share is the alarm tone (a tone string: the kit refuses a boolean); the share is the kit's tick,
// shown from the first frame and moved by configure; the dash is in the value cell before any frame.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} }; // the drives charts size themselves (timechart.js)
const { drivesPanel } = await import('../web/control/panels/drives.js');
const { LEGS } = await import('../web/control/common.js');

/** a drives panel on its window's body and title: rows are the leg meters (the body's first child); update feeds a sample */
function panel(torqueShare = 0.8) {
  const heard = [];
  const feed = { hist: { buf: [] }, span: () => 10, add() {}, remove() {}, redraw() {}, subscribe: (f) => heard.push(f) };
  const body = document.createElement('div'), title = document.createElement('span');
  const p = drivesPanel(body, { data: feed, title, rpmMax: 100, torqueShare });
  const update = (load) => heard.forEach((f) => f({ load }));
  return { ...p, update, rows: body.children[0].children, mini: title.children[0] };
}
/** a meter row's parts: the fill, the tick (both in the track), and the value cell */
const parts = (row) => {
  const track = row.children[1];
  return { fill: track.children[0], tick: track.children[1], val: row.children[2] };
};

test('before any frame: an empty fill and the dash in the value cell', () => {
  const { rows } = panel();
  for (const row of rows) {
    const { fill, val } = parts(row);
    assert.equal(fill.style.width, '0%');
    assert.equal(val.textContent, '–', 'the dash is set at build, not left empty');
  }
});

test('an unknown load (NaN, Infinity, -Infinity, null frame) is an empty fill and the dash, never NaN%', () => {
  const { update, rows } = panel();
  for (const bad of [NaN, Infinity, -Infinity]) {
    update(LEGS.map(() => bad));
    for (const row of rows) {
      const { fill, val } = parts(row);
      assert.equal(fill.style.width, '0%', `${bad}: width`);
      assert.equal(val.textContent, '–', `${bad}: the dash, not the text`);
      assert.equal(row.getAttribute('aria-valuenow'), null, `${bad}: no valuenow`);
    }
  }
  update(null);
  for (const row of rows) assert.equal(parts(row).val.textContent, '–', 'no frame: the dash');
});

test('a known load: its width and percent text; past the share the fill is the alarm tone, not the ones below', () => {
  const { update, rows, mini } = panel(0.8);
  update(LEGS.map((i) => (i === 1 ? 0.9 : 0.25)));
  assert.equal(parts(rows[0]).fill.style.width, '25%');
  assert.equal(parts(rows[0]).fill.className, 'fill');
  assert.equal(parts(rows[0]).val.textContent, '25 %');
  assert.equal(parts(rows[1]).fill.className, 'fill alarm', 'the tone is the string bad: a boolean would throw in the kit');
  assert.equal(parts(rows[1]).val.textContent, '90 %');
  assert.equal(mini.textContent, '90 % L1', 'the collapsed peak and its leg, red past the share');
});

test('the share is the kit tick: shown from the first frame, at torqueShare', () => {
  const { rows } = panel(0.8);
  const { tick } = parts(rows[0]);
  assert.equal(tick.style.left, '80%');
  assert.equal(tick.hasAttribute('hidden'), false, 'a tick the panel set is visible before any configure');
});

test('configure moves the tick to the new share, in every meter', () => {
  const { configure, rows } = panel(0.8);
  configure({ rpmMax: 100, torqueShare: 0.5 });
  for (const row of rows) assert.equal(parts(row).tick.style.left, '50%');
});
