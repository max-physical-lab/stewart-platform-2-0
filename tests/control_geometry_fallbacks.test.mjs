// The geometry stylesheet's fallbacks (M7): web/look/geometry.css holds the page's dynamic values, each var(--name, fallback). The fallback is the
// value the stylesheet had before Phase 7, when the call site wrote the inline style: an unset custom property (no call has set it yet)
// leaves the page exactly as it was. This test pins the file, row by row, to the table below: a changed fallback, a new or removed row, a
// reordered rule goes red. The rows with fallback null are a kit token read (var(--amber) and the like: the token is always defined by
// the kit's tokens.css, so there is nothing to fall back to), pinned as null so a fallback added there is a visible change too.
// The table is the file as it stood at Phase 7 (commit 987a1d08): 41 var() reads over 37 rules, each row [selector, property, fallback].
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const CSS = fileURLToPath(new URL('../web/look/geometry.css', import.meta.url));

// [selector, custom property, fallback text (null: a token read with no fallback)]
export const PINNED = [
  [".win", "--win-x", "auto"],
  [".win", "--win-y", "auto"],
  [".win", "--win-w", "auto"],
  [".win", "--win-z", "auto"],
  [".win", "--win-order", "0"],
  [".win", "--win-max-h", "var(--win-max-h-default, none)"],
  [".win .body", "--body-min-h", "auto"],
  [".win .body", "--body-oy", "visible"],
  [".sys.pick", "--pick-x", "auto"],
  [".sys.pick", "--pick-y", "auto"],
  [".libpop", "--lib-x", "auto"],
  [".libpop", "--lib-y", "auto"],
  [".viewpop", "--view-r", "auto"],
  [".viewpop", "--view-y", "auto"],
  [".gest-tip", "--tip-x", "auto"],
  [".gest-tip", "--tip-y", "auto"],
  [".gest-pins > .gest-pin", "--pin-x", "auto"],
  [".gest-pins > .gest-pin", "--pin-y", "auto"],
  [".guide.v", "--guide-x", "auto"],
  [".guide.h", "--guide-y", "auto"],
  [".ld-bar i", "--ld-w", "0"],
  [".meter .fill", "--bar-w", "auto"],
  [".gest-meter .fill", "--bar-w", "0"],
  [".key", "--key-ink", "var(--panel-muted)"],
  [".win .big.amber", "--amber", null],
  [".win .big.sky", "--sky", null],
  [".win .mini.over", "--red", null],
  [".shadow-tag", "--panel-ink", null],
  [".chart", "--chart-h", "auto"],
  [".vpose, .vcranks", "--stack-h", "auto"],
  [".dot", "--dot-ink", "transparent"],
  [".now .ring .word", "--word-size", "var(--text-data)"],
  [".eyeview", "--aspect", "auto"],
  [".ramp", "--ramp", "transparent"],
  [".heat-legend .ticks span", "--tick-x", "auto"],
  [".gauge-band", "--band-top", "auto"],
  [".gauge-band", "--band-bottom", "auto"],
  [".gauge-tgt", "--tgt-top", "auto"],
  [".gauge-now", "--now-top", "auto"],
  [".viewcube .cube", "--cube-t", "none"],
  [".viewcube .face", "--face-t", "none"],
];

// every var(--name, …) in the rules, in order, with the selector of its rule (balanced parentheses: a nested var is one row, its fallback whole)
export function fallbackRows(css) {
  const rows = [];
  for (const m of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const sel = m[1].replace(/\/\*[\s\S]*?\*\//g, '').trim().split(/\s+/).join(' ');
    if (sel.startsWith('@')) continue;
    const body = m[2];
    let i = 0;
    while ((i = body.indexOf('var(--', i)) >= 0) {
      let d = 0, j = i + 3;
      for (; j < body.length; j++) { if (body[j] === '(') d++; else if (body[j] === ')') { d -= 1; if (d === 0) break; } }
      const inner = body.slice(i + 4, j);
      const comma = inner.indexOf(',');
      rows.push([sel, comma < 0 ? inner : inner.slice(0, comma), comma < 0 ? null : inner.slice(comma + 1).trim()]);
      i = j;
    }
  }
  return rows;
}

test('the geometry stylesheet\'s var() fallbacks are the pinned table: each row, in order (the .win geometry, max-height and z, and the other custom properties)', () => {
  assert.deepEqual(fallbackRows(readFileSync(CSS, 'utf8')), PINNED);
});

test('the .win geometry fallbacks are auto (unset inline: the window keeps its own placement), z auto, max-height none (no cap set)', () => {
  const win = (name) => PINNED.find(([s, n]) => s === '.win' && n === name)?.[2];
  assert.equal(win('--win-x'), 'auto');
  assert.equal(win('--win-y'), 'auto');
  assert.equal(win('--win-w'), 'auto');
  assert.equal(win('--win-z'), 'auto');
  assert.equal(win('--win-max-h'), 'var(--win-max-h-default, none)');
});
