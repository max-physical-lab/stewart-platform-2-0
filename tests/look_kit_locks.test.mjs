// The page's look rules against the kit's locks (hwc's components.css). The kit locks a button, a seg option or a toggle with
// aria-disabled, never :disabled (lock.js), so a page rule that keys on :disabled never sees a locked control. Here the cascade
// is read from the rules themselves (happy-dom matches the selectors; :hover and :focus-visible are taken as held, to ask what
// a hover or a focus would paint): a locked tile in a paused dock is dimmed by the kit, and no hover tint or hover scale reaches
// a locked control. The allow-list at the end names every :disabled selector left in web/look and why it stays.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { Window } from 'happy-dom';

const HERE = dirname(fileURLToPath(import.meta.url));
const LOOK = join(HERE, '..', 'web', 'look');
assert.ok(process.env.HWC_WEB, 'HWC_WEB is not set: run through `sh tools/node-test.sh` (it names hwc\'s web directory)');
const KIT_LOOK = join(process.env.HWC_WEB ?? '', 'look');

const win = new Window();
globalThis.window = win;
globalThis.document = win.document;
const read = (dir, f) => readFileSync(join(dir, f), 'utf8');
// the sheets a control page loads: the kit's (components.css, desk.css, phone.css) then the page's (gestui.css, panes.css, console.css)
const SHEETS = ['components.css', 'desk.css', 'phone.css'].map((f) => read(KIT_LOOK, f)).join('\n')
  + '\n' + ['gestui.css', 'panes.css', 'console.css', 'viewmenu.css', 'console-phone.css', 'workspace.css'].map((f) => read(LOOK, f)).join('\n');

// the specificity of one selector: ids, classes (attributes, pseudo-classes), types; :where adds nothing, :is/:not/:has take their
// most specific argument; a pseudo-element is a type
const spec = (sel) => {
  let ids = 0, cls = 0, typ = 0;
  const s = sel.replace(/\/\*[\s\S]*?\*\//g, '');
  const scan = (t) => {
    let i = 0;
    while (i < t.length) {
      const c = t[i];
      if (c === ':' && t.startsWith(':where(', i)) { i = skip(t, i + 6); continue; }
      if (c === ':' && /^:(is|not|has)\(/.test(t.slice(i))) {
        const open = t.indexOf('(', i), end = skip(t, open + 1);
        const args = splitTop(t.slice(open + 1, end - 1)).map(spec);
        const best = args.reduce((a, b) => (b[0] * 1e6 + b[1] * 1e3 + b[2] > a[0] * 1e6 + a[1] * 1e3 + a[2] ? b : a), [0, 0, 0]);
        ids += best[0]; cls += best[1]; typ += best[2];
        i = end; continue;
      }
      if (c === '#') { ids++; i++; continue; }
      if (c === '.') { cls++; i++; continue; }
      if (c === '[') { cls++; i = skip(t, i + 1, ']'); continue; }
      if (c === ':') { cls++; i += t[i + 1] === ':' ? 2 : 1; while (i < t.length && /[\w-]/.test(t[i])) i++; continue; }
      if (/[a-z]/i.test(c)) { typ++; while (i < t.length && /[\w-]/.test(t[i])) i++; continue; }
      i++;
    }
  };
  scan(s);
  return [ids, cls, typ];
};
// the index after the group that opens at i-1 (close: its closer), nested parens counted
function skip(t, i, close = ')') {
  let depth = 1, j = i;
  const open = close === ')' ? '(' : '[';
  for (; j < t.length && depth > 0; j++) { if (t[j] === open) depth++; else if (t[j] === close) depth--; }
  return j;
}
const splitTop = (s) => { const out = []; let d = 0, cur = ''; for (const c of s) { if (c === '(' || c === '[') d++; if (c === ')' || c === ']') d--; if (c === ',' && d === 0) { out.push(cur); cur = ''; } else cur += c; } out.push(cur); return out.map((x) => x.trim()).filter(Boolean); };
const cmp = (a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2];

// the declarations of prop that reach el: the rules whose selector matches el once `state` (':hover' or ':focus-visible') is
// taken as held, or with no state at all (state null: only the selectors without one). Highest specificity wins, the later on a tie.
function winner(prop, el, state = null) {
  // (@media blocks are left out: the cascade here is the screen's, not a print or reduced-motion one)
  const text = SHEETS.replace(/\/\*[\s\S]*?\*\//g, '').replace(/@media[^{]*\{(?:[^{}]*\{[^{}]*\})*\s*\}/g, '');
  let best = null;
  for (const m of text.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const decls = [...m[2].matchAll(/([\w-]+)\s*:\s*([^;]+);?/g)].filter((d) => d[1] === prop);
    if (!decls.length) continue;
    for (const part of splitTop(m[1])) {
      if (part.startsWith('@') || part.startsWith('from') || part.startsWith('to') || /^\d/.test(part)) continue;
      const hasState = state && part.includes(state);
      if (state === null ? /:hover|:focus-visible/.test(part) : !hasState && /:hover|:focus-visible/.test(part)) continue;
      // happy-dom does not match :where(list)[attr]: the list is spread into its members (the same set, zero specificity in the sheet)
      // a pseudo-element (::-webkit-…) is a part of the element, not the element: no match here (named, not a silent failure)
      if (part.includes('::')) continue;
      const probe = (state ? part.split(state).join('') : part).replace(/:where\(([^()]*)\)([^,]*)/g, (_m, list, rest) => list.split(',').map((x) => `${x.trim()}${rest}`).join(', '));
      // a selector happy-dom cannot parse throws here and fails the test (a rule the test cannot read is not a rule that passes)
      if (!el.matches(probe)) continue;
      const sp = spec(part);
      if (best === null || cmp(sp, best.sp) >= 0) best = { sp, value: decls[decls.length - 1][2].trim() };
    }
  }
  return best?.value ?? null;
}

// the value a property paints on el: a var() is followed through the sheets' own custom properties (a token the sheets do not set stays a var())
const painted = (prop, el, state = null, depth = 0) => {
  const v = winner(prop, el, state);
  const m = v?.match(/^var\((--[\w-]+)\)$/);
  return m && depth < 8 && winner(m[1], el, state) !== null ? painted(m[1], el, state, depth + 1) : v;
};

const mount = (html, cls = '') => { document.body.className = cls; document.body.innerHTML = html; return document.body; };
const q = (s) => /** @type {Element} */ (document.querySelector(s));

test('a locked tile in a paused dock is dimmed by the kit (the paused rule never lights it), an unlocked one is lit', () => {
  mount('<div class="win"><div class="gui-a-dock paused"><div class="seg tiles" role="group"><button class="g-ic" id="locked" aria-disabled="true"></button>'
    + '<button class="g-ic" id="open"></button></div></div></div>');
  assert.equal(winner('opacity', q('#locked')), 'var(--disabled-opacity)', 'the kit dims the locked tile at the shared opacity');
  assert.equal(winner('opacity', q('#open')), '1', 'an unlocked tile in a paused dock is lit');
});

test('a locked tile gets no hover scale; an open one does', () => {
  mount('<div class="win"><div class="seg tiles" role="group"><button class="g-ic" id="locked" aria-disabled="true"></button>'
    + '<button class="g-ic" id="open"></button></div></div>');
  assert.equal(winner('transform', q('#locked'), ':hover'), winner('transform', q('#locked')), 'a locked tile\'s hover adds no transform');
  assert.equal(winner('transform', q('#open'), ':hover'), 'scale(1.04)');
});

test('a locked pitcher ✕ gets no hover colour; an open one takes the bad ink', () => {
  mount('<div class="win"><button class="x" id="locked" aria-disabled="true">×</button><button class="x" id="open">×</button></div>');
  assert.equal(winner('color', q('#locked'), ':hover'), winner('color', q('#locked')), 'a locked ✕ takes no hover colour');
  assert.equal(winner('color', q('#open'), ':hover'), 'var(--bad-ink)');
});

test('a pin chip keeps its ink on hover (the kit tint is the hover); its colour swap is on :focus-visible only', () => {
  mount('<div class="win"><div class="gest-pins"><button class="gest-pin opt" id="pin">✕ hit</button></div></div>');
  assert.equal(winner('color', q('#pin'), ':hover'), winner('color', q('#pin')), 'hover paints no colour');
  assert.equal(painted('background', q('#pin'), ':hover'), 'var(--panel)', 'the hover fill is the pill own panel, not the kit tint');
  assert.equal(painted('background', q('#pin')), 'var(--panel)', 'and unhovered the same');
  assert.equal(winner('color', q('#pin')), 'var(--panel-ink)');
  assert.equal(winner('color', q('#pin'), ':focus-visible'), 'var(--panel)', 'focus-visible keeps the swap');
  assert.equal(painted('background', q('#pin'), ':focus-visible'), 'var(--red)', 'focus-visible fills the pin red');
  assert.equal(winner('pointer-events', q('#pin')), 'auto', 'the pin takes the pointer (its .gest-pins parent is none)');
});

test('a locked console option shows the default cursor; an open one the pointer', () => {
  mount('<div class="viewpop"><button class="opt" id="locked" aria-disabled="true">Reset</button><button class="opt" id="open">Reset</button></div>');
  assert.equal(winner('cursor', q('#locked')), 'default');
  assert.equal(winner('cursor', q('#open')), 'pointer');
});

test('the dock note is ink when the dock is inert (Move); the muted ink otherwise', () => {
  mount('<div class="win"><div class="gui-a-dock inert"><p class="g-note" id="note">Pick ✋ Disturb to use the hands</p></div></div>');
  assert.equal(winner('color', q('#note')), 'var(--ink)', 'inert: the note reads in full ink');
  mount('<div class="win"><div class="gui-a-dock"><p class="g-note" id="note"></p></div></div>');
  assert.equal(winner('color', q('#note')), 'var(--ink-muted)', 'not inert: the muted ink');
});

test('Dir, Twist and Lift keep the old look: height auto, the soft fill unpressed, the 8px radius, the 2px focus ring; Lift pressed keeps the kit pill', () => {
  mount('<div class="win"><div class="g-mods"><button class="btn quiet" id="dir">Dir up</button>'
    + '<button class="btn quiet" id="lift" aria-pressed="true">Lift</button></div></div>');
  assert.equal(winner('height', q('#dir')), 'auto');
  assert.equal(winner('background', q('#dir')), 'var(--soft)');
  assert.equal(winner('border-radius', q('#dir')), '8px');
  assert.equal(winner('background', q('#lift')), 'var(--pill-on)', 'a pressed Lift keeps the kit pill');
  assert.equal(winner('outline', q('#dir'), ':focus-visible'), '2px solid var(--accent)');
});

test('the ✕ keeps its 18 px on the phone: the kit phone rule (40 px for every window button) gives way to the page min-height 0', () => {
  mount('<div class="win"><button class="x" id="x">×</button></div>', 'phone');
  assert.equal(winner('min-height', q('#x')), '0');
  assert.equal(winner('height', q('#x')), '18px');
});

test('the phone rule leaves the ± buttons and the pin chips their old height (0), and the tiles their 44 px', () => {
  mount('<div class="win"><div class="g-tiles"><div class="seg tiles" role="group"><button class="g-ic" id="tile"></button></div>'
    + '<div class="g-step"><button class="g-pm btn" id="pm">−</button></div></div><div class="gest-pins"><button class="gest-pin opt" id="pin">✕</button></div></div>', 'phone');
  assert.equal(winner('min-height', q('#pm')), '0');
  assert.equal(winner('min-height', q('#pin')), '0');
  assert.equal(winner('min-height', q('#tile')), '44px');
});

test('the pitcher rows: a 9ch label column (the longest caption, distance, is 8 characters), an 8ch value column, and the label font', () => {
  mount('<div class="win"><div class="pitch-rows"><div class="row" id="row"><label>distance</label><input type="range"><output class="line">1</output></div></div></div>');
  assert.equal(winner('grid-template-columns', q('#row')), '9ch minmax(0, 1fr) 8ch');
  assert.equal(winner('font', q('#row label')), 'var(--text-label) var(--font-mono)');
});

// a launch row names its mode in a hidden label (the kit's empty aria-hidden cell): no caption column, the track is 1fr and the 8ch value
test('a launch row with its hidden label has no caption column: minmax(0, 1fr) 8ch', () => {
  mount('<div class="win"><div class="pitch-rows"><div class="launch"><div class="row" id="row"><span aria-hidden="true"></span><input type="range"><output class="line">1</output></div></div></div></div>');
  assert.equal(winner('grid-template-columns', q('#row')), 'minmax(0, 1fr) 8ch');
});

// Move: the kinds, the modifiers and the gestures are kit-locked, so the kit dims each one once and the dock keeps no opacity of its own:
// a locked tile sits under no dimmed ancestor (one .45), and the ± row (not kit-locked) is dimmed by its own rule alone
test('Move: no ancestor of a locked control dims it again (one dim, the kit one), and the ± row is dimmed once by its own rule', () => {
  mount('<div class="win"><div class="gui-a-dock inert" id="dock"><div class="g-mods" id="mods"><button class="btn" id="lift" aria-disabled="true"></button></div>'
    + '<div class="g-tiles" id="tiles"><div class="seg tiles" role="group"><button class="g-ic" id="tile" aria-disabled="true"></button></div>'
    + '<div class="g-step" id="step"><button class="g-pm btn" id="pm">−</button></div></div></div></div>');
  assert.equal(winner('opacity', q('#mods')), null, 'the modifiers wrapper: no opacity of its own');
  assert.equal(winner('opacity', q('#tiles')), null, 'the tiles wrapper: no opacity of its own');
  assert.equal(winner('opacity', q('#tile')), 'var(--disabled-opacity)', 'the locked tile: the kit dims it once');
  assert.equal(winner('opacity', q('#lift')), 'var(--disabled-opacity)', 'the locked modifier: the kit dims it once');
  assert.equal(winner('opacity', q('#step')), 'var(--disabled-opacity, .35)', 'the ± row: its own single dim');
  for (const id of ['#tile', '#lift']) {
    for (let a = q(id).parentElement; a && a !== document.body; a = a.parentElement) {
      const o = winner('opacity', a);
      assert.ok(o === null || o === '1', `${id} under ${a.className}: opacity ${o}`);
    }
  }
});

// winner() reads the screen cascade only: the reduced-motion block is read as text, and the tile's hover scale and transition are off in it
test('reduced motion: the tile transform and transition are none, the hover included, in the prefers-reduced-motion block', () => {
  const block = read(LOOK, 'gestui.css').replace(/\/\*[\s\S]*?\*\//g, '').match(/@media \(prefers-reduced-motion: reduce\)\s*\{([\s\S]*?\n\})/)?.[1] ?? '';
  const rule = [...block.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find((m) => m[1].includes('.tiles > .g-ic:hover'));
  assert.ok(rule, 'the tile rule is in the reduced-motion block');
  assert.match(rule[2], /transition:\s*none/);
  assert.match(rule[2], /transform:\s*none/);
});

// the :disabled selectors left in web/look (stewart's sheets), each with the reason it stays. A new one fails this test until it is
// reviewed here. Native-disabled controls (inputs, selects, checkboxes) are the only ones the kit disables natively.
const ALLOW = {
  'console-phone.css': {
    '.console input[type=range]:disabled': 'a native range (the kit slider): disabled natively, so :disabled is its state',
  },
};
test('every :disabled selector left in web/look is on the allow-list with its reason (a new one is reviewed here)', () => {
  const found = {};
  for (const f of readdirSync(LOOK).filter((x) => x.endsWith('.css'))) {
    const text = read(LOOK, f).replace(/\/\*[\s\S]*?\*\//g, '');
    for (const m of text.matchAll(/([^{}]+)\{/g)) {
      for (const part of splitTop(m[1])) if (/:disabled|\[disabled\]/.test(part)) (found[f] ??= []).push(part);
    }
  }
  const expected = Object.fromEntries(Object.entries(ALLOW).map(([f, o]) => [f, Object.keys(o)]));
  const sorted = (o) => Object.fromEntries(Object.entries(o).map(([f, l]) => [f, [...l].sort()]));
  assert.deepEqual(sorted(found), sorted(expected));
  for (const [f, o] of Object.entries(ALLOW)) for (const [sel, why] of Object.entries(o)) assert.ok(why.length > 10, `${f}: ${sel} needs a reason`);
});

// the ⌘K palette's highlighted row (palette.js: .sel on its li) keeps the accent in every state of the row: the kit's hover tint is
// .btn:hover (0,4,0), so the row's own hover rule must be the one that paints, and an unhighlighted row keeps the tint
test('the palette: the highlighted row is accent and accent ink on hover; another row takes the kit hover tint', () => {
  mount('<ul class="pal-list"><li class="sel"><button class="btn quiet pal-row" id="row">x</button></li><li><button class="btn quiet pal-row" id="other">y</button></li></ul>');
  assert.equal(painted('background', q('#row')), 'var(--accent)');
  assert.equal(painted('color', q('#row')), 'var(--accent-ink)');
  assert.equal(painted('background', q('#row'), ':hover'), 'var(--accent)', 'hover keeps the accent (the kit tint would win without this rule)');
  assert.equal(painted('color', q('#row'), ':hover'), 'var(--accent-ink)', 'and the ink');
  assert.equal(painted('background', q('#other'), ':hover'), 'var(--hover)', 'an unhighlighted row takes the kit tint');
});

// the rows are out of the tab order and their press keeps the focus in the input: no rule paints a row on focus
test('no palette row rule keys on focus: a row is never focused (tabindex -1, its mousedown is prevented)', () => {
  assert.doesNotMatch(read(LOOK, 'workspace.css'), /pal-row:focus/);
});

// the legs meters' labels (L0..L5) keep the muted colour the panel's .muted label had (web/control/chart/legbars.js: the container's class)
test('a legbars label is painted in the panel muted ink, the meter value and track are not', () => {
  mount('<div class="legbars"><div class="meter"><span>L0</span><div class="track"></div><span class="val">–</span></div></div>');
  assert.equal(winner('color', q('.legbars .meter > span:first-child')), 'var(--panel-muted)');
  assert.notEqual(winner('color', q('.legbars .meter > .val')), 'var(--panel-muted)');
});

// the drives meters' labels (τ L0..L5) keep the muted ink too: the Drives panel's meters carry the class (web/control/panels/drives.js)
test('a drives meter label is painted in the panel muted ink, the meter value is not', () => {
  mount('<div class="drives-meters"><div class="meter"><span>τ L0</span><div class="track"></div><span class="val">–</span></div></div>');
  assert.equal(winner('color', q('.drives-meters .meter > span:first-child')), 'var(--panel-muted)');
  assert.notEqual(winner('color', q('.drives-meters .meter > .val')), 'var(--panel-muted)');
  // the class is on the panel's meters (a CSS rule for a class no element carries would pass the test above alone)
  assert.match(read(join(HERE, '..', 'web', 'control', 'panels'), 'drives.js'), /class: 'meters drives-meters'/);
});
