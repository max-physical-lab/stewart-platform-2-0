// The reach check (CLAUDE.md rule 6): the read-only agent page never reaches hwc's ui kit or web/control/ui.js. Three parts:
// (1) the module graph is dependency-cruiser's rule (.dependency-cruiser.cjs: its threat model is in that file's header), run here
//     on the real repo and on temporary trees that each break it once, so the rule is seen to bite;
// (2) the page's HTML loading surface (parse5) and its importmap are pinned to a snapshot: a change there is a person's review;
// (3) the modules the page reaches have no computed dynamic import (but one, named by expression) and no Worker.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { cruise } from 'dependency-cruiser';
import { init, parse } from 'es-module-lexer';
import { parse as parseHtml } from 'parse5';

await init;
const ROOT = fileURLToPath(new URL('..', import.meta.url));
const require = createRequire(import.meta.url);
const CFG = require('../.dependency-cruiser.cjs');
const HWC = realpathSync(process.env.HWC_WEB ?? join(ROOT, '.hwc-web'));
const KIT = join(HWC, 'ui', readdirSync(join(HWC, 'ui')).find((f) => f.endsWith('.js')));

/** Cruise `web/` under baseDir with the rule and options of the config file; the output (modules, summary). */
async function cruiseTree(baseDir) {
  const { forbidden, options: { enhancedResolveOptions, doNotFollow, moduleSystems, preserveSymlinks } } = CFG;
  const { output } = await cruise(['web'], { validate: true, baseDir, ruleSet: { forbidden }, doNotFollow, moduleSystems, preserveSymlinks, output: { type: 'json' } }, enhancedResolveOptions);
  return output;
}
const violations = (o) => o.summary.violations.map((v) => `${v.from} -> ${v.to}`);

/** Temporary tree: files {path: text} plus .hwc-web, a link to the kit's directory as the repo has it. */
function tree(files) {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), 'reach-')));
  for (const [p, text] of Object.entries(files)) {
    mkdirSync(dirname(join(dir, p)), { recursive: true });
    writeFileSync(join(dir, p), text);
  }
  symlinkSync(HWC, join(dir, '.hwc-web'));
  return dir;
}

// Each case is one module, web/shared/bad.js (plus what it needs), that reaches the kit one way; the rule must name that module.
const BROKEN = {
  'the absolute path of the kit file': { 'web/shared/bad.js': `import '${KIT}';` },
  'the bare name through the alias (hwc/)': { 'web/shared/bad.js': `import 'hwc/ui/index.js';` },
  'a relative path through the .hwc-web link': { 'web/shared/bad.js': `import '../../.hwc-web/ui/index.js';` },
  'a literal dynamic import': { 'web/shared/bad.js': `export const load = () => import('hwc/ui/index.js');` },
  'a literal dynamic import through the link': { 'web/shared/bad.js': `export const load = () => import('../../.hwc-web/ui/index.js');` },
  'a transitive reach through a second shared module': { 'web/shared/bad.js': `import './mid.js';`, 'web/shared/mid.js': `import 'hwc/ui/index.js';` },
  'web/control/ui.js (a file at the re-export path)': { 'web/shared/bad.js': `import '../control/ui.js';`, 'web/control/ui.js': `export const ui = 1;` },
  'a module under web/look': { 'web/look/bad.js': `import 'hwc/ui/index.js';` },
};

test('the real repo: no module the agent page reaches is the kit or control/ui.js, and the walk does reach the kit through the alias', async () => {
  const o = await cruiseTree(ROOT);
  assert.deepEqual(violations(o), []);
  const seen = new Set(o.modules.map((m) => m.source));
  assert.ok(seen.has('web/main.js') && seen.has('web/shared/boot.js'), 'the roots are in the graph');
  assert.ok(seen.has(relative(ROOT, join(HWC, 'agent.js'))), 'web/main.js reaches the kit agent.js through the hwc/ alias');
});

for (const [why, files] of Object.entries(BROKEN)) {
  test(`the rule bites: a shared module that reaches the kit by ${why} is a violation`, async () => {
    const dir = tree({ 'web/main.js': 'export {};', ...files });
    try {
      const bad = Object.keys(files).find((f) => /^web\/(shared|look)\//.test(f));
      assert.ok(violations(await cruiseTree(dir)).some((v) => v.startsWith(`${bad} -> `)), `expected ${bad} to be named`);
    } finally { rmSync(dir, { recursive: true, force: true }); }
  });
}

test('the rule is clean: the control page (not a root) may import the kit; a bare CDN name (three) is no violation', async () => {
  const dir = tree({ 'web/main.js': 'export {};', 'web/control/page.js': `import 'hwc/ui/index.js';`, 'web/shared/ok.js': `import 'three';` });
  try { assert.deepEqual(violations(await cruiseTree(dir)), []); } finally { rmSync(dir, { recursive: true, force: true }); }
});

// (2) The HTML loading surface: every element that can load a resource, template content included, and the importmap.
const SURFACE = ['script[type=importmap] inline', 'script[type=module] src=./main.js'];
const IMPORTMAP = { imports: { three: 'https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js', 'three/addons/': 'https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/', 'hwc/': '/hwc/' } };
const LOADERS = ['base', 'iframe', 'embed', 'object'];

/** Every element under node, in document order; a template's content is walked too. */
function elements(node, out = []) {
  for (const k of node.content?.childNodes ?? node.childNodes ?? []) {
    if (k.tagName) out.push(k);
    elements(k, out);
  }
  return out;
}
const attr = (el, n) => el.attrs.find((a) => a.name === n)?.value;

test("the agent page's HTML loading surface and importmap are the pinned snapshot (a change there fails for a person to review)", () => {
  const doc = parseHtml(readFileSync(join(ROOT, 'web/index.html'), 'utf8'));
  const els = elements(doc);
  const surface = els.flatMap((el) => {
    if (el.tagName === 'script') return [`script[type=${attr(el, 'type') ?? 'classic'}] ${attr(el, 'src') ? `src=${attr(el, 'src')}` : 'inline'}`];
    if (el.tagName === 'link' && ['modulepreload', 'preload'].includes(attr(el, 'rel'))) return [`link[rel=${attr(el, 'rel')}] href=${attr(el, 'href')}`];
    if (LOADERS.includes(el.tagName)) return [`${el.tagName} ${['src', 'href', 'data'].map((n) => attr(el, n)).filter(Boolean).join(' ')}`];
    return [];
  });
  assert.deepEqual(surface, SURFACE);
  const map = els.find((el) => el.tagName === 'script' && attr(el, 'type') === 'importmap');
  assert.deepEqual(JSON.parse(map.childNodes[0].value), IMPORTMAP);
});

// (3) The reached modules: from web/main.js and every web/shared and web/look module, through the cruised graph.
const isRoot = (s) => s === 'web/main.js' || /^web\/(shared|look)\//.test(s);
function reached(o) {
  const deps = new Map(o.modules.map((m) => [m.source, m.dependencies ?? []]));
  const seen = new Set([...deps.keys()].filter(isRoot));
  for (const s of seen) for (const d of deps.get(s) ?? []) {
    if (deps.has(d.resolved) && !seen.has(d.resolved)) seen.add(d.resolved);
  }
  return seen;
}
// Each computed dynamic import in a source, by its argument text (comments stripped). The walk does not follow these.
function computed(src) {
  const [imports] = parse(src);
  return imports.filter((i) => i.type === 'dynamic' && (i.specifier === undefined || i.glob))
    .map((i) => src.slice(i.dynamicStart + 1, i.importEnd - 1).replace(/^(\s|\/\*[\s\S]*?\*\/|\/\/[^\n]*)*/, '').replace(/(\s|\/\*[\s\S]*?\*\/|\/\/[^\n]*)*$/, ''));
}
// The one computed import the page reaches on purpose: hwc's shared/simplify.js loads meshoptimizer from a CDN at run time.
const RUNTIME_URL = { 'hwc/shared/simplify.js': { exprs: ['url'], why: 'loads meshoptimizer from a CDN at run time' } };

test('the modules the page reaches: no computed dynamic import but the named runtime one, and no Worker or SharedWorker', async () => {
  const o = await cruiseTree(ROOT);
  const found = {};
  for (const s of reached(o)) {
    if (!existsSync(join(ROOT, s))) continue; // a bare name (three/addons/…) the walk does not follow: not a file
    const abs = join(ROOT, s);
    const src = readFileSync(abs, 'utf8');
    const exprs = computed(src);
    const name = abs.startsWith(HWC + '/') ? `hwc/${relative(HWC, abs)}` : s; // a kit file by its name in hwc, as RUNTIME_URL writes it
    if (exprs.length) found[name] = exprs;
    assert.doesNotMatch(src, /new\s+(Shared)?Worker\s*\(/, `${s} starts a worker, which the reach walk does not follow`);
  }
  assert.deepEqual(found, Object.fromEntries(Object.entries(RUNTIME_URL).map(([k, v]) => [k, v.exprs])), 'computed import() names differ from RUNTIME_URL');
});

test('self-test: the computed-import scan sees a computed specifier and a template, and not a literal or a commented-out one', () => {
  assert.deepEqual(computed("import('./a.js'); import(x); import(/* @vite-ignore */ url); import(`./c/${q}.js`); // import(y)"), ['x', 'url', '`./c/${q}.js`']);
});
