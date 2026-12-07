// The colour pairs of the look sheets (this repo's web/look and hwc's look/*.css), as rules that need no browser. The bug these pin (12-07: the
// Components menu's chosen rows were white on near-white in light and dark on dark in dark): a state rule (.libitem[aria-pressed]) set a new
// FILL and left the INK to a rule that owns the other state of the same element (the kit's .btn[aria-pressed]: pill-on-ink), so the cascade
// paired one rule's fill with another's ink. The tokens themselves were fine in both themes (hw-console's own theme-contrast test checks them).
//   1. a state rule that sets a surface fill sets its ink in the same block (an ink is part of the fill);
//   2. an ink made for a fill (pill-on-ink, accent-ink, danger-ink) is set only with that fill in the same block;
//   3. no literal white or black colour: a colour that must follow the theme comes from a token.
// The real-browser side (computed colours at rest, hovered, focused and across a theme switch) is tests/browser/themecheck.mjs (npm run test:theme).
// A hit is fixed; a rule that is right as written goes in SAFE with the reason.
import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const HWC = process.env.HWC_WEB;
assert.ok(HWC, 'HWC_WEB is not set: run through `sh tools/node-test.sh`');
const WEB = join(dirname(fileURLToPath(import.meta.url)), '..', 'web');
const SHEETS = [WEB, HWC].flatMap((r) => (existsSync(join(r, 'look')) ? readdirSync(join(r, 'look')).filter((f) => f.endsWith('.css')).map((f) => join(r, 'look', f)) : []));

const STATE = /\[aria-(?:pressed|checked|expanded|selected|current)|\.on\b|\.sel\b|:hover|:focus|:active/;
const SURFACE = /^var\(--(?:field|field-line|soft|well|card|sys|panel|panel-line|pill-on|accent|danger|cube-face)\)/; // the fills that carry their own ink (--hover is a tint: the ink stays)
const DECORATION = /(?:\.box|\.dot|::before|::after|\bi\.on|\.fill)\s*$/; // a mark, not text on a fill
const FILL_OF = { 'pill-on-ink': 'pill-on', 'accent-ink': 'accent', 'danger-ink': 'danger' };

// rule: "sheet: selector" -> why it is right as written
const SAFE = {
  'gestui.css: .g-mods > .btn:not([aria-pressed="true"])': 'the soft tint under the kit button\'s --ink; a pressed one keeps the kit pill (the :not)',
  'panes.css: .rec-run[aria-current]': 'a row of plain ink text on --field-line, no ink rule of its own to split from',
  'script.css: .rrow[aria-current="true"] .rpick': 'the picked row: --well is a neutral tint, the ink stays the button\'s --ink',
  'script.css: .rrun[aria-current="true"]': 'the picked run: --well is a neutral tint, the ink stays',
  'console.css: .console .opt.danger:hover:not([aria-disabled="true"])': 'the same --danger fill as at rest, whose ink (.opt.danger) is already set',
  'components.css: .opt.danger:hover:not(:disabled, [aria-disabled="true"])': 'the same --danger fill as at rest, whose ink (.opt.danger) is already set',
  'workspace.css: .pal-list li.sel small': 'the fill is on the li.sel row that holds this text (workspace.css), the ink is the row\'s',
};

/** @returns {{sheet: string, selector: string, body: string}[]} every rule of a sheet (a media block's rules too), comments stripped */
const rulesOf = (/** @type {string} */ text, sheet = 'x.css') =>
  [...text.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => ({ sheet, selector: m[1].trim().replace(/\s+/g, ' '), body: m[2] }));
const decl = (/** @type {string} */ body, /** @type {string} */ prop) => new RegExp(`(?:^|[;\\s])${prop}\\s*:\\s*([^;]+)`).exec(body)?.[1].trim();

/** @returns {string[]} the problems of a rule list, each "sheet: selector — what" */
function problems(/** @type {ReturnType<typeof rulesOf>} */ rules) {
  const out = [];
  for (const { sheet, selector, body } of rules) {
    const key = `${sheet}: ${selector}`;
    if (key in SAFE) continue;
    const bg = decl(body, 'background(?:-color)?'), ink = decl(body, 'color');
    if (STATE.test(selector) && bg && SURFACE.test(bg) && !ink && !DECORATION.test(selector)) out.push(`${key} — sets ${bg} and no color: its ink comes from another rule`);
    const fill = ink && /^var\(--([\w-]+)\)/.exec(ink)?.[1];
    if (fill && fill in FILL_OF && !(bg && bg.includes(`--${FILL_OF[fill]}`))) out.push(`${key} — sets ${ink} without ${FILL_OF[fill]} as its fill`);
    if (/(?:^|[\s:(,])(?:white|black)\b(?![-\w])/.test([bg, ink, decl(body, 'border(?:-color)?'), decl(body, 'fill'), decl(body, 'stroke')].filter(Boolean).join(' '))) out.push(`${key} — a literal white or black: use a token`);
  }
  return out;
}

test('the detector sees the bug it is for, and passes the rules that are right', () => {
  const bad = rulesOf('.libitem[aria-pressed="true"] { border-color: transparent; background: var(--field); }\n.x { color: var(--pill-on-ink); }\n.y { background: white; }');
  assert.equal(problems(bad).length, 3);
  const ok = rulesOf('.libitem[aria-pressed="true"] { background: var(--field); color: var(--ink); }\n.btn[aria-pressed="true"] { background: var(--pill-on); color: var(--pill-on-ink); }\n.opt:hover { background: var(--hover); }\n.w { white-space: nowrap; }\n.n .box { background: var(--accent); }');
  assert.deepEqual(problems(ok), []);
});

test('a state rule sets its fill and its ink together; a fill ink only goes with its fill; no literal white or black', () => {
  const rules = SHEETS.flatMap((f) => rulesOf(readFileSync(f, 'utf8'), f.slice(f.lastIndexOf('/') + 1)));
  assert.ok(rules.length > 500, 'the sheets were read');
  assert.deepEqual(problems(rules), []);
});

test('every SAFE entry still names a rule that exists (a stale entry hides nothing, but misleads)', () => {
  const keys = new Set(SHEETS.flatMap((f) => rulesOf(readFileSync(f, 'utf8'), f.slice(f.lastIndexOf('/') + 1)).map((r) => `${r.sheet}: ${r.selector}`)));
  assert.deepEqual(Object.keys(SAFE).filter((k) => !keys.has(k)), []);
});
