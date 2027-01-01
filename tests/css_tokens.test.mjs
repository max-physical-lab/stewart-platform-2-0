// The design tokens (hwc/web/look/tokens.css) as a contract: every var(--x) of the look sheets and every
// token('--x') read by the shared modules names a variable that exists (tokens.css, a component's own
// declaration in look/, or one a script sets), tokens.css and the look sheets use only the two font
// weights (400, 600) and no hard-coded color outside tokens.css, and hwc/web/shared/tokens.js caches a read
// until the theme changes.
import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

// the pages' files: this machine's web/ and hwc's browser modules (the importmap's hwc/…; tools/node-test.sh sets HWC_WEB)
const HWC = process.env.HWC_WEB;
assert.ok(HWC, 'HWC_WEB is not set: run through `sh tools/node-test.sh` (it names hwc\'s web directory)');
const ROOTS = [join(dirname(fileURLToPath(import.meta.url)), '..', 'web'), HWC];
const read = (rel) => readFileSync(join(ROOTS.find((r) => existsSync(join(r, rel))) ?? ROOTS[0], rel), 'utf8');
const files = (dir, ext) => [...new Set(ROOTS.filter((r) => existsSync(join(r, dir))).flatMap((r) => readdirSync(join(r, dir), { recursive: true })
  .filter((f) => f.endsWith(ext)).map((f) => `${dir}/${f}`)))].sort();

const LOOK = files('look', '.css');
const TOKENS = 'look/tokens.css';
const SHARED_JS = [...files('shared', '.js'), 'look/stage.js', 'control/eyeview.js'];

// a declaration: "--x:" at the start of a line, after a brace or a semicolon, or inside a style string
const DECL = /(?:^|[;{\s'"`])(--[\w-]+)\s*:/gm;
const names = (text, re) => new Set([...text.matchAll(re)].map((m) => m[1]));

test('every var(--x) of the look sheets is defined: in tokens.css, in a look sheet, or by a script', () => {
  const defined = new Set(names(read(TOKENS), DECL));
  for (const f of LOOK) for (const n of names(read(f), DECL)) defined.add(n);
  for (const f of files('control', '.js').concat(files('shared', '.js'), files('replay', '.js'), files('operator', '.js'), files('ui', '.js'))) {
    for (const m of read(f).matchAll(/setProperty\(\s*['"`](--[\w-]+)/g)) defined.add(m[1]);
    for (const m of read(f).matchAll(/setVar\([\s\S]*?['"`](--[\w-]+)['"`]/g)) defined.add(m[1]); // a custom property set through style.js (setVar)
    for (const n of names(read(f), DECL)) defined.add(n);
  }
  const undefinedUses = [];
  for (const f of LOOK) for (const n of names(read(f), /var\(\s*(--[\w-]+)/g)) if (!defined.has(n)) undefinedUses.push(`${f}: ${n}`);
  assert.deepEqual(undefinedUses, [], 'a var() names no defined token');
});

test('every token(--x) read by the shared modules is defined in tokens.css or a look sheet', () => {
  const tokens = new Set(names(read(TOKENS), DECL));
  for (const f of LOOK) for (const n of names(read(f), DECL)) tokens.add(n);
  const undefinedReads = [];
  for (const f of SHARED_JS) for (const n of names(read(f), /token\(\s*['"`](--[\w-]+)/g)) if (!tokens.has(n)) undefinedReads.push(`${f}: ${n}`);
  assert.deepEqual(undefinedReads, [], 'a token() names no defined token');
});

test('the detector sees what it looks for', () => {
  assert.deepEqual([...names(':root {\n  --a: 1px; --b: var(--c);\n}', DECL)], ['--a', '--b']);
  assert.deepEqual([...names('color: var(--ink) var(--x, #fff)', /var\(\s*(--[\w-]+)/g)], ['--ink', '--x']);
  assert.deepEqual([...names("token('--amber') token(\"--sky\")", /token\(\s*['"`](--[\w-]+)/g)], ['--amber', '--sky']);
});

test('weights: tokens.css and the look sheets use 400 and 600 only', () => {
  const bad = [];
  for (const f of [TOKENS, ...LOOK]) {
    if (/font(?:-weight)?\s*:[^;{}]*\b(?:500|700)\b/.test(read(f))) bad.push(`${f}: font weight 500 or 700`);
    if (/--weight-[\w-]+\s*:\s*(?:500|700)\b/.test(read(f))) bad.push(`${f}: weight token 500 or 700`);
  }
  assert.deepEqual(bad, []);
  assert.match(read(TOKENS), /--weight-regular:\s*400;/);
  assert.match(read(TOKENS), /--weight-strong:\s*600;/);
});

test('no hard-coded color in the look sheets outside tokens.css', () => {
  const hard = LOOK.filter((f) => f !== TOKENS).flatMap((f) => (read(f).match(/#[0-9a-fA-F]{3,8}\b|rgba?\(/g) ?? []).map((c) => `${f}: ${c}`));
  assert.deepEqual(hard, []);
});

test('shared/tokens.js: read, cache, and drop the cache on a theme change', async () => {
  const values = { '--amber': '#f1b35b', '--sky': '#7cc3ee' };
  let reads = 0;
  const observers = [];
  const listeners = [];
  globalThis.getComputedStyle = () => ({ getPropertyValue: (n) => { reads++; return ` ${values[n]} `; } });
  globalThis.document = { documentElement: {} };
  globalThis.MutationObserver = class { constructor(cb) { this.cb = cb; observers.push(this); } observe() {} };
  globalThis.window = { matchMedia: () => ({ addEventListener: (_, f) => listeners.push(f) }) };
  const { token } = await import('hwc/shared/tokens.js');
  assert.equal(token('--amber'), '#f1b35b');
  assert.equal(token('--amber'), '#f1b35b');
  assert.equal(reads, 1, 'the second read is cached');
  values['--amber'] = '#000000';
  observers[0].cb();
  assert.equal(token('--amber'), '#000000', 'a theme change (data-theme) clears the cache');
  assert.equal(token('--sky'), '#7cc3ee');
  listeners[0]();
  values['--sky'] = '#111111';
  assert.equal(token('--sky'), '#111111', 'a system color-scheme change clears the cache');
});

// A button reads the size and surface its window sets (.win, .win.card, .btn.sm) and declares none of
// them: a declaration on the button would shadow the window's value. Every read falls back to the base.
test('a button reads its --btn-* variables with a fallback and declares none of them', () => {
  const rule = read('look/components.css').match(/^\.btn, \.seg button, \.seg-b \{([^}]*)\}/m);
  assert.ok(rule, 'the button rule is in components.css');
  assert.doesNotMatch(rule[1], /--btn-[\w-]+\s*:/, 'the button rule declares no --btn-*');
  const bare = LOOK.flatMap((f) => (read(f).match(/var\(\s*--btn-[\w-]+\s*\)/g) ?? []).map((v) => `${f}: ${v}`));
  assert.deepEqual(bare, [], 'a --btn-* read has a fallback');
});
