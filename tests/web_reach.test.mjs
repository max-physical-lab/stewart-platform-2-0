// The reach check (CLAUDE.md rule 6): the read-only agent page never reaches hwc's ui kit or web/control/ui.js. (1) The module graph:
// dependency-cruiser's rule (.dependency-cruiser.cjs; its threat model is that file's header), and on each reached module an acorn AST
// scan: no computed import() (but one, named), no Worker, SharedWorker or serviceWorker, no loadSimplifier rename or argument. Each is
// run on the real repo and on temporary trees that break it once. (2) The HTML loading surface (parse5): pinned, and refused for on*,
// javascript:, data:, frame, base, iframe, embed, object and a meta refresh to javascript:.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { parse } from 'acorn';
import { cruise } from 'dependency-cruiser';
import { parse as parseHtml } from 'parse5';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const CFG = createRequire(import.meta.url)('../.dependency-cruiser.cjs'); // throws ".hwc-web missing" here when the link is absent
const HWC = CFG.HWC_WEB;
const KIT_FILES = readdirSync(join(HWC, 'ui')).filter((f) => f.endsWith('.js')).map((f) => join(HWC, 'ui', f));
const BAD = 'web/shared/bad.js';
const FLOOR = 30; // the real repo's walk reaches 34 modules: a floor far below, so only an unresolved or cut graph trips it
const ABSOLUTE = /^(\/|file:|https?:)/;
const SERVICE = /^(Shared)?Worker$|^serviceWorker$/;
// The one computed import() the reached code uses on purpose: simplify.js loads meshoptimizer from a CDN at run time (by this name).
const RUNTIME = { 'hwc/shared/simplify.js': 'url' };

/** Cruise `web/` under baseDir with the config's options and the given rule (the config's by default). Every cruise goes through here. */
async function cruiseTree(baseDir, forbidden = CFG.forbidden) {
  const { options: { enhancedResolveOptions, doNotFollow, moduleSystems, preserveSymlinks } } = CFG;
  const { output } = await cruise(['web'], { validate: true, baseDir, ruleSet: { forbidden }, doNotFollow, moduleSystems, preserveSymlinks, output: { type: 'json' } }, enhancedResolveOptions);
  return output;
}
/** Temporary tree: files {path: text} plus .hwc-web, a link to the kit's directory as the repo has it, and web/vendor linked to the repo's vendored three. */
function tree(files) {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), 'reach-')));
  for (const [p, text] of Object.entries(files)) { mkdirSync(dirname(join(dir, p)), { recursive: true }); writeFileSync(join(dir, p), text); }
  symlinkSync(HWC, join(dir, '.hwc-web'));
  symlinkSync(join(ROOT, 'web', 'vendor'), join(dir, 'web', 'vendor'));
  return dir;
}
/** The reached modules: web/main.js and every web/shared and web/look module, and what the cruised graph reaches from them. */
const isRoot = (s) => s === 'web/main.js' || /^web\/(shared|look)\//.test(s);
function reached(o) {
  const deps = new Map(o.modules.map((m) => [m.source, m.dependencies ?? []]));
  const seen = new Set([...deps.keys()].filter(isRoot));
  for (const s of seen) for (const d of deps.get(s) ?? []) if (deps.has(d.resolved)) seen.add(d.resolved);
  return seen;
}
/**
 * A bare name the walk may leave unresolved: an importmap key (or a `prefix/`) whose target is either an https URL (a CDN) or a
 * root-absolute path under /vendor/ that names an existing file in the tree's web/vendor (the vendored copy, checked on disk).
 * Anything else, an unmapped name included, stays a violation.
 */
function bare(m, imports, webDir) {
  return Object.entries(imports).some(([k, url]) => {
    if (!(k.endsWith('/') ? m.startsWith(k) : m === k)) return false;
    if (/^https:\/\//.test(url)) return true;
    if (!url.startsWith('/vendor/')) return false;
    const vendor = join(webDir, 'vendor');
    const file = join(webDir, url, k.endsWith('/') ? m.slice(k.length) : '');
    return file.startsWith(`${vendor}${sep}`) && existsSync(file) && statSync(file).isFile();
  });
}

/** Every ESTree node under n, pre-order: a plain recursion. */
function* walk(n) {
  yield n;
  for (const [k, v] of Object.entries(n)) if (k !== 'loc') for (const c of [v].flat()) if (c && typeof c.type === 'string') yield* walk(c);
}
const isStr = (n) => n.type === 'Literal' && typeof n.value === 'string';

/** What a reached module must not have, as file:line:col findings (name: its file's name in hwc, or its path in the repo). */
function scanAst(rel, src, name) {
  let ast;
  try { ast = parse(src, { sourceType: 'module', ecmaVersion: 'latest', locations: true }); } catch (e) {
    return [`${rel}:${e.loc?.line ?? 1}:${(e.loc?.column ?? 0) + 1} -> does not parse: ${e.message}`];
  }
  const nodes = [...walk(ast)], at = (n) => `${rel}:${n.loc.start.line}:${n.loc.start.column + 1}`, out = [], computed = [];
  // loadSimplifier: a call with no argument is its only use. Its import or export rename, or any other reference, is refused.
  const calls = new Set(nodes.filter((n) => n.type === 'CallExpression' && n.callee.type === 'Identifier' && n.callee.name === 'loadSimplifier' && !n.arguments.length).map((n) => n.callee));
  const named = new Set(nodes.flatMap((n) => (n.type === 'ImportSpecifier' ? [n.imported, n.local] : n.type === 'FunctionDeclaration' && n.id ? [n.id] : [])));
  for (const n of nodes) {
    if (n.type === 'Identifier' && SERVICE.test(n.name)) out.push(`${at(n)} -> ${n.name} (a worker: any identifier, key or member)`);
    if (isStr(n) && SERVICE.test(n.value)) out.push(`${at(n)} -> "${n.value}" (a worker by name)`);
    if (n.type === 'ImportExpression' && !isStr(n.source)) computed.push(n);
    if (n.type === 'ImportSpecifier' || n.type === 'ExportSpecifier') {
      const [a, b] = n.type === 'ImportSpecifier' ? [n.imported, n.local] : [n.local, n.exported];
      if ((a.name ?? a.value) !== (b.name ?? b.value) && [a, b].some((x) => (x.name ?? x.value) === 'loadSimplifier')) out.push(`${at(n)} -> loadSimplifier renamed (an import or export as)`);
    }
    if (n.type === 'Identifier' && n.name === 'loadSimplifier' && !calls.has(n) && !named.has(n)) out.push(`${at(n)} -> loadSimplifier referenced or passed an argument`);
  }
  const runtime = RUNTIME[name];
  if (!(computed.length === 1 && runtime && computed[0].source.type === 'Identifier' && computed[0].source.name === runtime)) {
    out.push(...computed.map((n) => `${at(n)} -> computed import() (not the one named runtime import)`));
  }
  return out;
}

/** Everything the reach check refuses under baseDir: the rule's violations, the unresolved names, and each reached module's AST findings. */
async function findings(baseDir, imports = IMPORTS) {
  const o = await cruiseTree(baseDir);
  const out = o.summary.violations.map((v) => `${v.from} -> ${v.to}`);
  const deps = new Map(o.modules.map((m) => [m.source, m.dependencies ?? []]));
  for (const s of reached(o)) {
    for (const d of deps.get(s) ?? []) {
      if (ABSOLUTE.test(d.module)) out.push(`${s} -> ${d.module} (root-absolute or URL specifier)`);
      else if (d.couldNotResolve && !bare(d.module, imports, join(baseDir, 'web'))) out.push(`${s} -> ${d.module} (does not resolve, or is not an https name in the importmap)`);
    }
    const abs = resolve(baseDir, s);
    if (!existsSync(abs) || abs.split(sep).includes('node_modules')) continue; // a bare name is no file; node_modules is never followed
    const name = abs.startsWith(`${HWC}${sep}`) ? `hwc/${relative(HWC, abs)}` : s;
    out.push(...scanAst(s, readFileSync(abs, 'utf8'), name));
  }
  return out;
}
const refusedIn = (fs, file) => fs.some((f) => f.startsWith(`${file} -> `) || f.startsWith(`${file}:`));

// (1) The module graph and the AST scan. The real repo first: clean, not vacuous, and the alias reaches the kit.
test('the real repo: the reach check finds nothing; the walk reaches FLOOR modules, including the kit agent.js through the alias', async () => {
  assert.deepEqual(await findings(ROOT), []);
  const seen = reached(await cruiseTree(ROOT));
  assert.ok(seen.size >= FLOOR, `only ${seen.size} modules reached: the walk is vacuous`);
  assert.ok(seen.has('web/main.js') && seen.has(relative(ROOT, join(HWC, 'agent.js'))), 'web/main.js reaches the kit agent.js through the alias');
});
test('the pattern is the kit’s real location: the rule with from = control/page.js reports the kit, so the pattern matches it', async () => {
  const rule = { ...CFG.forbidden[0], from: { path: '^web/control/page\\.js$' } };
  const { summary: { violations } } = await cruiseTree(ROOT, [rule]);
  assert.ok(violations.some((v) => v.to.includes('/ui/')), `no kit violation: ${JSON.stringify(violations.map((v) => v.to))}`);
});
test('legal reach: the control page (not a root) may import the kit; a bare name vendored under web/vendor (three) is no violation; a template, comment, regex or string may name Worker', async () => {
  const dir = tree({
    'web/main.js': 'export {};', 'web/control/page.js': "import 'hwc/ui/index.js';", 'web/shared/ok.js': "import 'three';",
    'web/look/text.js': "// new Worker(u)\nexport const s = `new Worker(${u})`, t = 'Worker failed', re = /new Worker/;",
  });
  try { assert.deepEqual(await findings(dir), []); } finally { rmSync(dir, { recursive: true, force: true }); }
});
// Each case is one module (a deliberately bad module under web/shared/ or web/look/) plus what it needs, that breaks the check one way: it must be named.
const BROKEN = {
  ...Object.fromEntries(KIT_FILES.map((f) => [`the absolute path of ${f.split(sep).pop()}`, { [BAD]: `import '${f}';` }])),
  'the bare name through the alias (hwc/)': { [BAD]: "import 'hwc/ui/index.js';" },
  'a relative path through the .hwc-web link': { [BAD]: "import '../../.hwc-web/ui/index.js';" },
  'a literal dynamic import': { [BAD]: "export const load = () => import('hwc/ui/index.js');" },
  'a transitive reach through a second shared module': { [BAD]: "import './mid.js';", 'web/shared/mid.js': "import 'hwc/ui/index.js';" },
  'web/control/ui.js (a file at the re-export path)': { [BAD]: "import '../control/ui.js';", 'web/control/ui.js': 'export const ui = 1;' },
  'a module under web/look': { 'web/look/bad.js': "import 'hwc/ui/index.js';" },
  'a root-absolute specifier (/hwc/ui/index.js)': { [BAD]: "import '/hwc/ui/index.js';" },
  'a root-absolute dynamic import': { [BAD]: "export const load = () => import('/hwc/ui/index.js');" },
  'a URL specifier': { [BAD]: "import 'https://cdn.example.test/x.js';" },
  'an unresolved relative specifier': { [BAD]: "import './missing.js';" },
  'an unresolved bare name that is not in the importmap': { [BAD]: "import 'parse5';" },
  'a computed import()': { [BAD]: 'export const load = (u) => import(u);' },
  'a template import with no substitution': { [BAD]: 'export const load = () => import(`./mid.js`);', 'web/shared/mid.js': 'export {};' },
  'a Worker inside a template substitution': { [BAD]: 'export const s = `${new Worker("x.js")}`;' },
  'new self.Worker(': { [BAD]: "new self.Worker('x.js');" },
  'new (Worker)(': { [BAD]: "export const w = new (Worker)('x.js');" },
  'const W = Worker': { [BAD]: 'const W = Worker; export const w = new W(1);' },
  'new SharedWorker(': { [BAD]: "new SharedWorker('x.js');" },
  'a Worker named by a string': { [BAD]: "export const W = globalThis['Worker'];" },
  'a Worker object key': { [BAD]: 'export const o = { Worker: 1 };' },
  'a regex with // then new Worker (codeOf broke)': { [BAD]: 'const re = /\\/\\//; new Worker(u);' },
  "a regex with ' then new Worker": { [BAD]: "const re = /'/; new Worker(u);" },
  'a backtick regex then new Worker': { [BAD]: 'const re = /`/; new Worker(u);' },
  'a destructured Worker alias': { [BAD]: 'const { Worker: W } = globalThis; new W(u);' },
  'a member of a global alias': { [BAD]: 'const g = globalThis; new g.Worker(u);' },
  'serviceWorker.register': { [BAD]: "navigator.serviceWorker.register('/sw.js');" },
  'loadSimplifier renamed on import': { [BAD]: "import { loadSimplifier as load } from 'hwc/shared/simplify.js';\nexport const s = load();" },
  'loadSimplifier with an argument': { [BAD]: "import { loadSimplifier } from 'hwc/shared/simplify.js';\nexport const s = loadSimplifier('https://evil.example.test/x.js');" },
  'loadSimplifier referenced, not called': { [BAD]: "import { loadSimplifier } from 'hwc/shared/simplify.js';\nexport const f = loadSimplifier;" },
  'a module that does not parse': { [BAD]: 'export const = ;' },
};
for (const [why, files] of Object.entries(BROKEN)) {
  test(`the reach check refuses: ${why}`, async () => {
    const dir = tree({ 'web/main.js': 'export {};', ...files }), bad = Object.keys(files).find((f) => /^web\/(shared|look)\//.test(f));
    try { assert.ok(refusedIn(await findings(dir), bad), `expected ${bad} to be named`); } finally { rmSync(dir, { recursive: true, force: true }); }
  });
}
// The importmap is a parameter of the bare-name rule: a bare name that maps to a relative path or a non-https URL is refused.
for (const [why, imports, name] of [
  ['a relative path', { three: './local/three.js' }, 'three'],
  ['an http (not https) URL', { 'three/addons/': 'http://cdn.example.test/jsm/' }, 'three/addons/x.js'],
  ['a vendor path with no file behind it', { three: '/vendor/three/build/missing.js' }, 'three'],
  ['a vendor path that escapes web/vendor', { 'three/addons/': '/vendor/three/examples/jsm/' }, 'three/addons/../../../../../../etc/passwd'],
]) {
  test(`the importmap's bare names: ${name} mapped to ${why} is refused`, async () => {
    const dir = tree({ 'web/main.js': 'export {};', [BAD]: `import '${name}';` });
    try { assert.ok(refusedIn(await findings(dir, imports), BAD), 'a bare name not mapped to https must be named'); } finally { rmSync(dir, { recursive: true, force: true }); }
  });
}
test('the .hwc-web guard: a missing link fails with the one fix (the config’s kitDir, no child process)', () => {
  assert.throws(() => CFG.kitDir(join(ROOT, 'no-such-link')), /\.hwc-web missing: run npm run lint/);
});

// (2) The HTML loading surface: pinned for the real page; refused for the elements and attributes that can load or run code.
const SURFACE = ['link[rel=icon] href=./icon.svg', 'link[rel=stylesheet] href=/hwc/look/tokens.css', 'script[type=importmap] inline', 'script[type=module] src=./shared/fresh.js', 'script[type=module] src=./main.js'];
const IMPORTMAP = { imports: { three: '/vendor/three/build/three.module.js', 'three/addons/': '/vendor/three/examples/jsm/', 'hwc/': '/hwc/' } };
const attr = (el, n) => el.attrs.find((a) => a.name === n)?.value;
const elements = (node) => (node.content ?? node).childNodes ? [...(node.content ?? node).childNodes].flatMap((k) => (k.tagName ? [k, ...elements(k)] : elements(k))) : [];
const REFUSED_ELEMENTS = ['base', 'iframe', 'embed', 'object', 'frame'];

/** The loading surface (pinned entries), the refused entries (an element that loads a frame or base, an on* handler, a javascript: or data: value, a meta refresh to javascript:), and the importmap. */
function surfaceOf(html) {
  const els = elements(parseHtml(html));
  const refused = els.flatMap((el) => {
    const why = [];
    if (REFUSED_ELEMENTS.includes(el.tagName)) why.push(`<${el.tagName}>`);
    if (el.tagName === 'meta' && /^refresh$/i.test(attr(el, 'http-equiv') ?? '') && /javascript:/i.test(attr(el, 'content') ?? '')) why.push('meta refresh to javascript:');
    for (const a of el.attrs) {
      if (/^on[a-z]+$/.test(a.name)) why.push(`${a.name} (an event handler: the pattern also refuses one, fail-closed)`); // `one` too
      if (/^javascript:/i.test(a.value.replace(/[\x00-\x20]/g, ''))) why.push(`${a.name}=javascript:`);
      if (/^[\x00-\x20]*data:/i.test(a.value)) why.push(`${a.name}=data:`);
    }
    return why.map((w) => `${el.tagName} ${w}`);
  });
  const surface = els.flatMap((el) => {
    if (el.tagName === 'script') return [`script[type=${attr(el, 'type') ?? 'classic'}] ${attr(el, 'src') ? `src=${attr(el, 'src')}` : 'inline'}`];
    if (el.tagName === 'link') return [`link[rel=${(attr(el, 'rel') ?? '').toLowerCase().split(/\s+/).filter(Boolean).join(' ')}] href=${attr(el, 'href')}`];
    return [];
  });
  const map = els.find((el) => el.tagName === 'script' && attr(el, 'type') === 'importmap');
  return { surface, refused, importmap: map ? JSON.parse(map.childNodes[0].value) : null };
}
const IMPORTS = surfaceOf(readFileSync(join(ROOT, 'web/agent.html'), 'utf8')).importmap.imports;

test("the agent page's HTML: the pinned loading surface and importmap, nothing refused", () => {
  const { surface, refused, importmap } = surfaceOf(readFileSync(join(ROOT, 'web/agent.html'), 'utf8'));
  assert.deepEqual([refused, surface, importmap], [[], SURFACE, IMPORTMAP]);
});
test('the HTML check refuses an on* handler (`one` too), a javascript: URL (tab-split, any case), a data: value, and reads rel as lower-cased tokens', () => {
  assert.ok(surfaceOf('<body onload="x()"></body>').refused.length > 0);
  assert.ok(surfaceOf('<body one="x"></body>').refused.length > 0);
  assert.ok(surfaceOf('<a href="java&#9;Script:alert(1)">x</a>').refused.length > 0);
  assert.ok(surfaceOf('<img src=" data:image/png;base64,AA">').refused.length > 0);
  assert.ok(surfaceOf('<link rel="Stylesheet  PRELOAD" href="./x.js">').surface.includes('link[rel=stylesheet preload] href=./x.js'));
});
for (const [el, html] of [
  ['base', '<base href="https://evil.example.test/">'],
  ['iframe', '<iframe src="./x.html"></iframe>'],
  ['embed', '<embed src="./x.svg">'],
  ['object', '<object data="./x.svg"></object>'],
  ['frame', '<frameset><frame src="./x.html"></frameset>'],
  ['meta', '<meta http-equiv="refresh" content="0; url=javascript:alert(1)">'],
]) {
  test(`the HTML check refuses <${el}>`, () => {
    assert.ok(surfaceOf(html).refused.some((r) => r.startsWith(`${el} `)), `no refusal for ${el}`);
  });
}

// (3) Self-tests: the scanner reads .js, .mjs and .cjs under tests/ recursively, and only web_reach imports dependency-cruiser or cruises.
/** The tests/ files (.js, .mjs, .cjs, recursively) that call cruise() or name dependency-cruiser, except web_reach itself. */
function cruiseCallers(dir, rel = '') {
  return readdirSync(join(dir, rel), { withFileTypes: true }).flatMap((e) => {
    const r = join(rel, e.name);
    if (e.isDirectory()) return cruiseCallers(dir, r);
    if (!/\.(m?js|cjs)$/.test(e.name) || r === 'web_reach.test.mjs') return [];
    return /\bcruise\s*\(|['"`]dependency-cruiser(\/[^'"`]*)?['"`]/.test(readFileSync(join(dir, r), 'utf8')) ? [r] : [];
  });
}
test('self-test: only web_reach calls cruise or names dependency-cruiser; the scan reads .js, .mjs and .cjs, recursively', () => {
  assert.deepEqual(cruiseCallers(join(ROOT, 'tests')), []);
  const dir = mkdtempSync(join(tmpdir(), 'callers-'));
  try {
    mkdirSync(join(dir, 'sub'));
    writeFileSync(join(dir, 'a.js'), 'cruise(x);');
    writeFileSync(join(dir, 'sub', 'b.cjs'), "require('dependency-cruiser');");
    writeFileSync(join(dir, 'c.txt'), 'cruise(x);');
    assert.deepEqual(cruiseCallers(dir).sort(), ['a.js', join('sub', 'b.cjs')]);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
