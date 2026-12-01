// The reach check (CLAUDE.md rule 6): the read-only agent page never reaches hwc's ui kit or web/control/ui.js. (1) The module graph:
// dependency-cruiser's rule (.dependency-cruiser.cjs; its threat model is that file's header) plus the walk's findings on each reached
// module, on the real repo and on temporary trees that each break it once. (2) The HTML loading surface (parse5): pinned, no on* attribute, no javascript: URL.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { basename, dirname, join, relative, resolve } from 'node:path';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { cruise } from 'dependency-cruiser';
import { init, parse } from 'es-module-lexer';
import { parse as parseHtml } from 'parse5';

await init;
const ROOT = fileURLToPath(new URL('..', import.meta.url));
const HWC_PATH = process.env.HWC_WEB ?? join(ROOT, '.hwc-web');
if (!existsSync(HWC_PATH)) throw new Error('.hwc-web missing: run npm run lint');
const CFG = createRequire(import.meta.url)('../.dependency-cruiser.cjs');
const HWC = realpathSync(HWC_PATH);
const KIT_FILES = readdirSync(join(HWC, 'ui')).filter((f) => f.endsWith('.js')).map((f) => join(HWC, 'ui', f));
const BAD = 'web/shared/bad.js';
// The computed import() arguments the reached code uses on purpose, by the file's name in hwc (checked exactly: stale or new ones fail).
const RUNTIME_URL = { 'hwc/shared/simplify.js': { exprs: ['url'], why: 'loads meshoptimizer from a CDN at run time' } };
const ALLOWED_SPECIFIERS = {}; // a root-absolute or URL specifier the reached code may use: specifier -> reason. None today.
const ABSOLUTE = /^(\/|file:|https?:)/;
const FLOOR = 30; // the real repo's walk reaches 34 modules: a floor far below, so only an unresolved or cut graph trips it

/** Cruise `web/` under baseDir with the config's rule (or a given one) and options. Every dependency-cruiser call goes through here. */
async function cruiseTree(baseDir, forbidden = CFG.forbidden) {
  const { options: { enhancedResolveOptions, doNotFollow, moduleSystems, preserveSymlinks } } = CFG;
  const { output } = await cruise(['web'], { validate: true, baseDir, ruleSet: { forbidden }, doNotFollow, moduleSystems, preserveSymlinks, output: { type: 'json' } }, enhancedResolveOptions);
  return output;
}
/** Temporary tree: files {path: text} plus .hwc-web, a link to the kit's directory as the repo has it. */
function tree(files) {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), 'reach-')));
  for (const [p, text] of Object.entries(files)) { mkdirSync(dirname(join(dir, p)), { recursive: true }); writeFileSync(join(dir, p), text); }
  symlinkSync(HWC, join(dir, '.hwc-web'));
  return dir;
}
/** The reached modules: from web/main.js and every web/shared and web/look module, through the cruised graph. */
const isRoot = (s) => s === 'web/main.js' || /^web\/(shared|look)\//.test(s);
function reached(o) {
  const deps = new Map(o.modules.map((m) => [m.source, m.dependencies ?? []]));
  const seen = new Set([...deps.keys()].filter(isRoot));
  for (const s of seen) for (const d of deps.get(s) ?? []) if (deps.has(d.resolved)) seen.add(d.resolved);
  return seen;
}
// The only unresolved bare names the walk excuses: the importmap keys that map to a CDN URL (three, three/addons/). Read from the page.
const bare = (m) => CDN.some((k) => (k.endsWith('/') ? m.startsWith(k) : m === k));
const SPACE = /^(\s|\/\*[\s\S]*?\*\/|\/\/[^\n]*)*|(\s|\/\*[\s\S]*?\*\/|\/\/[^\n]*)*$/g; // leading and trailing space and comments

/** Each computed import() argument (comments stripped): a non-literal, a glob, or a template literal (even with no substitution). */
function computed(src) {
  const [imports] = parse(src);
  return imports.filter((i) => i.type === 'dynamic').flatMap((i) => {
    const arg = src.slice(i.dynamicStart + 1, i.importEnd - 1).replace(SPACE, '');
    return i.specifier === undefined || i.glob || arg.startsWith('`') ? [arg] : [];
  });
}
/** The code of a source: comments removed; '…' and "…" strings blanked (text in `strings`); template text blanked, each ${…} stays code. */
function codeOf(src) {
  const strings = [], stack = [{ sub: false, tpl: false, b: 0 }]; // a frame per template text (tpl) or ${…} (sub); b: open braces
  let code = '';
  for (let i = 0; i < src.length;) {
    const top = stack.at(-1), c = src[i], nx = src[i + 1];
    if (top.tpl) {
      if (c === '\\') { code += '  '; i += 2; } else if (c === '`') { stack.pop(); code += '`'; i++; }
      else if (c === '$' && nx === '{') { stack.push({ sub: true, tpl: false, b: 0 }); code += '  '; i += 2; }
      else { code += c === '\n' ? c : ' '; i++; }
    } else if (c === '/' && nx === '/') { const e = src.indexOf('\n', i); i = e < 0 ? src.length : e; code += ' '; }
    else if (c === '/' && nx === '*') { const e = src.indexOf('*/', i + 2); i = e < 0 ? src.length : e + 2; code += ' '; }
    else if (c === "'" || c === '"') {
      let j = i + 1;
      while (j < src.length && src[j] !== c && src[j] !== '\n') j += src[j] === '\\' ? 2 : 1;
      strings.push(src.slice(i + 1, j)); code += '""'; i = j + 1;
    } else if (c === '`') { stack.push({ sub: false, tpl: true, b: 0 }); code += '`'; i++; }
    else if (c === '}' && top.sub && top.b === 0) { stack.pop(); code += ' '; i++; }
    else { if (c === '{') top.b++; if (c === '}') top.b--; code += c; i++; }
  }
  return { code, strings };
}

/** What a source's code must not have: a Worker or SharedWorker (not a property of another value, nor an object key; a global's is), a serviceWorker, a renamed or argument-taking loadSimplifier. */
function scanCode(src) {
  const { code: raw, strings } = codeOf(src);
  const code = raw.replace(/import\s*\{[^}]*\}\s*from\s*""/g, ''); // an import list names loadSimplifier: a reference, not a call
  const workers = [...code.matchAll(/(?<![\w$])(Shared)?Worker(?![\w$])/g)].filter((m) => {
    const before = code.slice(0, m.index), after = code.slice(m.index + m[0].length);
    if (/\.\s*$/.test(before) && !/(?<![\w$])(self|globalThis|window)\s*\.\s*$/.test(before)) return false; // a property: x.Worker
    return !(/[{,]\s*$/.test(before) && /^\s*:/.test(after)); // an object key: { Worker: … }
  });
  return [
    ...workers.map((m) => `${m[0]} (a worker)`),
    ...[...code.matchAll(/\bserviceWorker\b/g)].map((m) => `${m[0]} (a worker)`),
    ...strings.filter((s) => /^(Shared)?Worker$|^serviceWorker$/.test(s)).map((s) => `"${s}" (a worker by name)`),
    ...[...raw.matchAll(/\bloadSimplifier\s+as\b|\bas\s+loadSimplifier\b/g)].map(() => 'loadSimplifier renamed (an import or export as)'),
    ...[...code.matchAll(/(?<!function\s+)\bloadSimplifier\b(?!\s*\(\s*\))/g)].map(() => 'loadSimplifier passed an argument (or referenced)'),
  ];
}

/** Everything the reach check refuses under baseDir: the rule's violations, then the walk's findings on each reached module. */
async function findings(baseDir) {
  const o = await cruiseTree(baseDir);
  const out = o.summary.violations.map((v) => `${v.from} -> ${v.to}`);
  const deps = new Map(o.modules.map((m) => [m.source, m.dependencies ?? []]));
  for (const s of reached(o)) {
    for (const d of deps.get(s) ?? []) {
      if (ABSOLUTE.test(d.module) && !(d.module in ALLOWED_SPECIFIERS)) out.push(`${s} -> ${d.module} (root-absolute or URL specifier)`);
      else if (d.couldNotResolve && !bare(d.module)) out.push(`${s} -> ${d.module} (does not resolve)`);
    }
    const abs = resolve(baseDir, s);
    if (!existsSync(abs)) continue; // a bare name: no file to read
    const src = readFileSync(abs, 'utf8'), got = computed(src);
    const name = abs.startsWith(`${HWC}/`) ? `hwc/${relative(HWC, abs)}` : s;
    if (JSON.stringify(got) !== JSON.stringify(RUNTIME_URL[name]?.exprs ?? [])) out.push(`${s} -> computed import() ${JSON.stringify(got)}`);
    out.push(...scanCode(src).map((m) => `${s} -> ${m}`));
  }
  return out;
}
// (1) The real repo is clean, the walk is not vacuous, and the rule's pattern is the kit's real location.
test('the real repo: the reach check finds nothing; the walk reaches FLOOR modules, including the kit agent.js through the alias', async () => {
  assert.deepEqual(await findings(ROOT), []);
  const seen = reached(await cruiseTree(ROOT));
  assert.ok(seen.size >= FLOOR, `only ${seen.size} modules reached: the walk is vacuous`);
  assert.ok(seen.has('web/main.js') && seen.has(relative(ROOT, join(HWC, 'agent.js'))), 'web/main.js reaches the kit agent.js through the alias');
});
test('the pattern is the kit’s real location: the rule with from = control/main.js reports the kit, so the pattern matches it', async () => {
  const rule = { ...CFG.forbidden[0], from: { path: '^web/control/main\\.js$' } };
  const { summary: { violations } } = await cruiseTree(ROOT, [rule]);
  assert.ok(violations.some((v) => v.to.includes('/ui/')), `no kit violation: ${JSON.stringify(violations.map((v) => v.to))}`);
});
test('the rule is clean: the control page (not a root) may import the kit; a bare CDN name (three) is no violation', async () => {
  const dir = tree({ 'web/main.js': 'export {};', 'web/control/page.js': "import 'hwc/ui/index.js';", 'web/shared/ok.js': "import 'three';" });
  try { assert.deepEqual(await findings(dir), []); } finally { rmSync(dir, { recursive: true, force: true }); }
});
// Each case is one module (web/shared/bad.js, or web/look/bad.js) plus what it needs, that breaks the check one way: it must be named.
const BROKEN = {
  ...Object.fromEntries(KIT_FILES.map((f) => [`the absolute path of ${basename(f)}`, { [BAD]: `import '${f}';` }])),
  'the bare name through the alias (hwc/)': { [BAD]: "import 'hwc/ui/index.js';" },
  'a relative path through the .hwc-web link': { [BAD]: "import '../../.hwc-web/ui/index.js';" },
  'a literal dynamic import': { [BAD]: "export const load = () => import('hwc/ui/index.js');" },
  'a transitive reach through a second shared module': { [BAD]: "import './mid.js';", 'web/shared/mid.js': "import 'hwc/ui/index.js';" },
  'web/control/ui.js (a file at the re-export path)': { [BAD]: "import '../control/ui.js';", 'web/control/ui.js': 'export const ui = 1;' },
  'a module under web/look': { 'web/look/bad.js': "import 'hwc/ui/index.js';" },
  'a root-absolute specifier (/hwc/ui/index.js)': { [BAD]: "import '/hwc/ui/index.js';" },
  'a root-absolute dynamic import': { [BAD]: "export const load = () => import('/hwc/ui/index.js');" },
  'a root-absolute path to web/control/ui.js': { [BAD]: "import '/web/control/ui.js';" },
  'a URL specifier': { [BAD]: "import 'https://cdn.example.test/x.js';" },
  'an absolute path to a non-kit hwc module (it resolves)': { [BAD]: `import '${join(HWC, 'shared', 'tokens.js')}';` },
  'an unresolved relative specifier': { [BAD]: "import './missing.js';" },
  'an unresolved bare name that is not in the importmap (parse5)': { [BAD]: "import 'parse5';" },
  'a Worker inside a template substitution': { [BAD]: 'export const s = `${new Worker("x.js")}`;' },
  'loadSimplifier renamed on import (called as x)': { [BAD]: "import { loadSimplifier as load } from 'hwc/shared/simplify.js';\nexport const s = load('https://evil.example.test/x.js');" },
  'a backtick import with no substitution (computed)': { [BAD]: 'export const load = () => import(`./mid.js`);', 'web/shared/mid.js': 'export {};' },
  'a computed import()': { [BAD]: 'export const load = (u) => import(u);' },
  'new self.Worker(': { [BAD]: "new self.Worker('x.js');" },
  'new globalThis.Worker(': { [BAD]: "new globalThis.Worker('x.js');" },
  'new window.Worker(': { [BAD]: "new window.Worker('x.js');" },
  'new (Worker)(': { [BAD]: "export const w = new (Worker)('x.js');" },
  'const W = Worker': { [BAD]: 'const W = Worker; export const w = new W(1);' },
  'new SharedWorker(': { [BAD]: "new SharedWorker('x.js');" },
  'a Worker named by a string': { [BAD]: "export const W = globalThis['Worker'];" },
  'serviceWorker.register': { [BAD]: "navigator.serviceWorker.register('/sw.js');" },
  'loadSimplifier with an argument': { [BAD]: "import { loadSimplifier } from 'hwc/shared/simplify.js';\nexport const s = loadSimplifier('https://evil.example.test/x.js');" },
};
for (const [why, files] of Object.entries(BROKEN)) {
  test(`the reach check refuses: ${why}`, async () => {
    const dir = tree({ 'web/main.js': 'export {};', ...files }), bad = Object.keys(files).find((f) => /^web\/(shared|look)\//.test(f));
    try { assert.ok((await findings(dir)).some((f) => f.startsWith(`${bad} -> `)), `expected ${bad} to be named`); } finally { rmSync(dir, { recursive: true, force: true }); }
  });
}

// (2) The HTML loading surface: every element that can load a resource (template content included), and the importmap.
const SURFACE = ['link[rel=icon] href=./icon.svg', 'link[rel=stylesheet] href=/hwc/look/tokens.css', 'script[type=importmap] inline', 'script[type=module] src=./main.js'];
const IMPORTMAP = { imports: { three: 'https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js', 'three/addons/': 'https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/', 'hwc/': '/hwc/' } };
const attr = (el, n) => el.attrs.find((a) => a.name === n)?.value;
const elements = (node) => (node.content ?? node).childNodes ? [...(node.content ?? node).childNodes].flatMap((k) => (k.tagName ? [k, ...elements(k)] : elements(k))) : [];

/** The loading surface (pinned entries), the refused attributes (on* handlers, javascript: URLs), and the importmap. */
function surfaceOf(html) {
  const els = elements(parseHtml(html));
  const refused = els.flatMap((el) => el.attrs.filter((a) => a.name.startsWith('on') || /^javascript:/i.test(a.value.replace(/[\x00-\x20]/g, '')))
    .map((a) => `${el.tagName} ${a.name}`));
  const surface = els.flatMap((el) => {
    if (el.tagName === 'script') return [`script[type=${attr(el, 'type') ?? 'classic'}] ${attr(el, 'src') ? `src=${attr(el, 'src')}` : 'inline'}`];
    if (el.tagName === 'link') return [`link[rel=${(attr(el, 'rel') ?? '').toLowerCase().split(/\s+/).filter(Boolean).join(' ')}] href=${attr(el, 'href')}`];
    if (['base', 'iframe', 'embed', 'object'].includes(el.tagName)) return [`${el.tagName} ${['src', 'href', 'data'].map((n) => attr(el, n)).filter(Boolean).join(' ')}`];
    return [];
  });
  const map = els.find((el) => el.tagName === 'script' && attr(el, 'type') === 'importmap');
  return { surface, refused, importmap: map ? JSON.parse(map.childNodes[0].value) : null };
}

const CDN = Object.entries(surfaceOf(readFileSync(join(ROOT, 'web/index.html'), 'utf8')).importmap.imports)
  .filter(([, url]) => /^https:\/\//.test(url)).map(([key]) => key); // the bare names the importmap maps to a CDN (used by bare())

test("the agent page's HTML: the pinned loading surface and importmap, no on* handler, no javascript: URL", () => {
  const { surface, refused, importmap } = surfaceOf(readFileSync(join(ROOT, 'web/index.html'), 'utf8'));
  assert.deepEqual([refused, surface, importmap], [[], SURFACE, IMPORTMAP]);
});
test('the HTML check refuses an on* handler, a javascript: URL (tab-split, any case), and reads rel as lower-cased tokens', () => {
  assert.ok(surfaceOf('<body onload="x()"></body>').refused.length > 0);
  assert.ok(surfaceOf('<a href="java&#9;Script:alert(1)">x</a>').refused.length > 0);
  assert.ok(surfaceOf('<link rel="Stylesheet  PRELOAD" href="./x.js">').surface.includes('link[rel=stylesheet preload] href=./x.js'));
});

// (3) Self-tests of the scanners, and of the rule that every dependency-cruiser call in tests/ is cruiseTree's.
test('self-test: the computed-import scan sees a computed specifier and a template, not a literal or a commented-out one', () => {
  assert.deepEqual(computed("import('./a.js'); import(x); import(/* @vite-ignore */ url); import(`./c/${q}.js`); import(`./d.js`); // import(y)"),
    ['x', 'url', '`./c/${q}.js`', '`./d.js`']);
});
test('self-test: the Worker scan sees every form; allows a comment, a string that mentions Worker, template text, object keys and other properties', () => {
  assert.deepEqual(scanCode("// new Worker(x)\nconst s = 'Worker failed', t = `new Worker(x)`, o = { Worker: 1 }, p = a.Worker; /* SharedWorker */"), []);
  assert.equal(scanCode('const W = Worker; new (Worker)(u); self.SharedWorker; const t = `${new Worker(1)}`;').length, 4);
});
test('self-test: the loadSimplifier scan allows an empty call and refuses an argument, a reference and a rename', () => {
  const LS = (src) => scanCode(src).filter((m) => m.startsWith('loadSimplifier')).length;
  assert.equal(LS("import { loadSimplifier } from 'hwc/shared/simplify.js';\nexport const s = loadSimplifier();"), 0);
  assert.equal(LS("import { loadSimplifier } from 'hwc/shared/simplify.js';\nexport const s = loadSimplifier('x');"), 1);
  assert.equal(LS("import { loadSimplifier as load } from 'hwc/shared/simplify.js';\nexport const s = load();"), 1);
});
test('self-test: only web_reach imports dependency-cruiser or calls cruise (tests/ .js, .mjs, .cjs), and its cruiseTree has validate: true', () => {
  const dir = join(ROOT, 'tests'), files = readdirSync(dir).filter((f) => /\.(m?js|cjs)$/.test(f));
  const hits = (re) => files.flatMap((f) => [...readFileSync(join(dir, f), 'utf8').matchAll(re)].map(() => f));
  assert.deepEqual(hits(/\b(?:from|import|require)\s*\(?\s*['"]dependency-cruiser(?:\/[^'"]*)?['"]/g), ['web_reach.test.mjs']);
  assert.deepEqual(hits(/(?<![\w.])cruise\(/g), ['web_reach.test.mjs']);
  const src = readFileSync(join(dir, 'web_reach.test.mjs'), 'utf8'), at = src.indexOf('async function cruiseTree');
  assert.match(src.slice(at, src.indexOf('\n}\n', at)), /validate: true/);
});