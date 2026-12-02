// The gesture line (web/look/gestui.css .gest-line, the popover ghud-line.js makes) has its grid only while it is shown. A `display` on the
// base rule overrides the UA rule that hides a closed [popover] (issue #191: an empty 20x47 box, hit-testable, at rest). The browser check
// of the same rule: the closed line has display none and no rect at the spot the box was (the probe is in the issue's record).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const CSS = readFileSync(new URL('../web/look/gestui.css', import.meta.url), 'utf8');
const rules = (sel) => [...CSS.matchAll(new RegExp(`(^|\\})\\s*${sel.replace(/[.:()]/g, (c) => `\\${c}`)}\\s*\\{([^}]*)\\}`, 'gm'))].map((m) => m[2]);

test('the base .gest-line rule sets no display, so a closed popover stays display: none (UA)', () => {
  const base = rules('.gest-line');
  assert.equal(base.length, 1, 'one base rule');
  assert.doesNotMatch(base[0], /(^|[;\s])display\s*:/, 'the base rule has no display');
});

test('the grid is set only on the open popover', () => {
  const open = rules('.gest-line:popover-open');
  assert.equal(open.length, 1, 'one open rule');
  assert.match(open[0], /display\s*:\s*grid/);
});
