// The Machine window's command row keeps its three commands on one line: the CSS that does it (web/control/power.js, hwc/web/look/components.css).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

// look/: this machine's own sheets (gestui, panes) and hwc's (components...: HWC_WEB, set by tools/node-test.sh)
const css = (path) => readFileSync(path === 'gestui.css' || path === 'panes.css' ? new URL(`../web/look/${path}`, import.meta.url)
  : `${process.env.HWC_WEB}/look/${path}`, 'utf8');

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
