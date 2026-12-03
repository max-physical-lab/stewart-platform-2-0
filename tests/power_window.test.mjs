// The Power card's words and the CSS that keeps its command row on one line (web/control/power.js, hwc/web/look/components.css).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { powerView } from '../web/control/power/view.js';

// look/: this machine's own sheets (gestui, panes) and hwc's (components...: HWC_WEB, set by tools/node-test.sh)
const css = (path) => readFileSync(path === 'gestui.css' || path === 'panes.css' ? new URL(`../web/look/${path}`, import.meta.url)
  : `${process.env.HWC_WEB}/look/${path}`, 'utf8');

test('power off: the instruction first, then where the platform rests (the title keeps the full sentence)', () => {
  assert.equal(powerView({ state: 'off', drives: [], fault: null }).say,
    'Enable holds the platform here, then pick a mode. Off: it rests where it fell.');
});

test('power off with a tripped leg: the clear comes first, unchanged', () => {
  const p = { state: 'off', drives: ['tripped', 'on', 'on', 'on', 'on', 'on'], fault: null };
  assert.equal(powerView(p).say, 'drives disabled; a leg is still tripped: Clear it, then Enable');
});

test('the three Power commands stay on one line: nowrap in the row, the small size pads less (no global .btn change)', () => {
  const c = css('components.css');
  assert.match(c, /\.cells > button \{[^}]*white-space: nowrap;[^}]*min-width: 0;/);
  assert.match(c, /\.win\[data-size="s"\] \.cells\.three > button \{ padding-inline:/);
  assert.doesNotMatch(c, /\n\.btn \{[^}]*white-space/);
});

test('the dock width is not forced with !important (gestui.css)', () => {
  const g = css('gestui.css');
  assert.doesNotMatch(g, /\.win\.gui-a[^{]*\{[^}]*width:[^;}]*!important/);
});
