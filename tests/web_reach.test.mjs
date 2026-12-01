// The reach check (the agent page, read-only): what web/index.html loads, transitively (its module script, the ES imports of each
// module, hwc/… through hwc's web modules), never reaches the ui kit (hwc/web/ui/, its top-level directory only) nor
// web/control/ui.js (which re-exports the kit). The walk also starts from every JS module under web/shared and web/look, imported or
// not: a shipped file nothing imports is still served. Imports are read by es-module-lexer, a real parser: comments and strings are
// not code; a dynamic import whose specifier is computed is refused (the walk cannot follow it).
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { init, parse } from 'es-module-lexer';

await init;

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const WEB = join(ROOT, 'web');
const HWC = process.env.HWC_WEB ?? join(ROOT, '.hwc-web'); // hwc's web modules (tools/node-test.sh sets it; lint.sh links .hwc-web)
const KIT = join(HWC, 'ui') + sep;
const CONTROL_UI = join(WEB, 'control', 'ui.js');
const rel = (/** @type {string} */ f) => relative(ROOT, f);

/** line:column (1-based) of an offset in a source. */
const at = (src, off) => {
  const before = src.slice(0, off).split('\n');
  return `${before.length}:${before.at(-1).length + 1}`;
};

/** The files that load a runtime URL on purpose through a computed dynamic import, by name (hwc's files as hwc/<path>), each with
 *  its reason: the walk does not follow that import. Every other computed import fails (a named list, not an in-file marker any
 *  file could add). */
export const RUNTIME_URL = new Map([['hwc/shared/simplify.js', 'loads meshoptimizer from a CDN at run time']]);
const nameOf = (/** @type {string} */ f) => (f.startsWith(HWC) ? `hwc/${relative(HWC, f)}` : rel(f));

/** The module specifiers of a source: static imports, export-from, literal dynamic imports (bare names included). A dynamic import
 *  whose specifier is computed (import(x), import(`./a/${b}.js`)) throws, named with its file and position, unless the file is
 *  in RUNTIME_URL (runtime = true): then it is not followed. */
export function specs(src, name = 'source', runtime = false) {
  const [imports] = parse(src);
  const out = [];
  for (const i of imports) {
    if (i.type === 'import-meta') continue;
    if (i.type === 'dynamic' && (i.specifier === undefined || i.glob)) {
      if (runtime) continue;
      const kw = src.lastIndexOf('import', i.dynamicStart);
      throw new Error(`${name}:${at(src, kw)}: a dynamic import with a computed specifier; the reach check follows only import('<literal>'); a file that loads a runtime URL on purpose goes in RUNTIME_URL with its reason`);
    }
    out.push(i.specifier);
  }
  return out;
}

/** The file a specifier names, or null for a bare package (three) and a URL. */
export function target(from, spec) {
  if (spec.startsWith('./') || spec.startsWith('../')) return resolve(dirname(from), spec);
  if (spec.startsWith('hwc/') || spec.startsWith('/hwc/')) return resolve(HWC, spec.replace(/^\/?hwc\//, ''));
  if (spec.startsWith('/')) return resolve(WEB, spec.slice(1));
  return null;
}

/** An HTML tag's attributes, by lower-cased name (a value-less attribute is ''; quotes may be double, single or none). */
function attrsOf(tagBody) {
  const a = {};
  for (const m of tagBody.matchAll(/([^\s"'>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g)) {
    a[m[1].toLowerCase()] = m[2] ?? m[3] ?? m[4] ?? '';
  }
  return a;
}

/** The module scripts of an HTML page (type="module" and src, in any attribute order), as files. */
export function entries(html, page) {
  const out = [];
  for (const [, body] of html.matchAll(/<script\b([^>]*)>/gi)) {
    const a = attrsOf(body);
    if (a.type !== 'module' || a.src == null) continue;
    out.push(target(page, a.src) ?? resolve(dirname(page), a.src));
  }
  return out;
}

/** The walk's roots: the agent page, and every JS module under web/shared and web/look (jsUnder lists a directory's .js files). */
export function roots(jsUnder = listJs) {
  return [join(WEB, 'index.html'), ...['shared', 'look'].flatMap((d) => jsUnder(join(WEB, d)))];
}

function listJs(dir) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? listJs(join(dir, e.name))
    : e.name.endsWith('.js') ? [join(dir, e.name)] : []));
}

/** Every file reached from the starts (read(file) -> source or null), the chain that first reached each, and the problems: a
 *  missing file, an import outside the repo and hwc, and a reached ui-kit file or web/control/ui.js. */
export function reach(starts, read = (f) => (existsSync(f) ? readFileSync(f, 'utf8') : null)) {
  const seen = new Map(); // file -> the file that first imported it (null for a start)
  const problems = [];
  const todo = starts.map((s) => [s, null]);
  while (todo.length) {
    const [file, from] = todo.shift();
    if (seen.has(file)) continue;
    seen.set(file, from);
    const src = read(file);
    if (src == null) { problems.push(`${from ? rel(from) : 'a start'} loads ${rel(file)}: not a file`); continue; }
    if (file.endsWith('.html')) { todo.push(...entries(src, file).map((t) => [t, file])); continue; }
    for (const spec of specs(src, rel(file), RUNTIME_URL.has(nameOf(file)))) {
      const t = target(file, spec);
      if (t == null) continue;
      if (!t.startsWith(ROOT) && !t.startsWith(HWC)) { problems.push(`${rel(file)} imports "${spec}": outside the repo and hwc`); continue; }
      todo.push([t, file]);
    }
  }
  for (const f of seen.keys()) {
    if (!f.startsWith(KIT) && f !== CONTROL_UI) continue;
    const chain = [];
    for (let p = f; p; p = seen.get(p) ?? null) chain.unshift(rel(p));
    problems.push(`reaches ${rel(f)} (${chain.join(' -> ')})`);
  }
  return { seen, problems };
}

test('the agent page (web/index.html, its module graph, and every web/shared and web/look module) reaches no ui-kit module', () => {
  const { seen, problems } = reach(roots());
  assert.ok(seen.size > 5, `the walk from index.html found ${seen.size} files: it is blind`);
  assert.ok(seen.has(join(HWC, 'agent.js')), 'the walk does not reach hwc/agent.js from web/main.js');
  assert.deepEqual(problems, [], problems.join('\n'));
});

test('self-test: an unimported web/shared module that imports the kit is caught; the same file is clean when it is not a root', () => {
  const orphan = join(WEB, 'shared', 'orphan.js');
  const format = join(HWC, 'ui', 'format.js');
  const files = {
    [join(WEB, 'index.html')]: '<script type="module" src="./main.js"></script>',
    [join(WEB, 'main.js')]: '',
    [orphan]: "import { show } from 'hwc/ui/format.js';\n",
    [format]: '',
  };
  const read = (f) => files[f] ?? null;
  const withRoots = reach(roots((dir) => (dir.endsWith('shared') ? [orphan] : [])), read);
  assert.ok(withRoots.problems.includes(`reaches ${rel(format)} (${rel(orphan)} -> ${rel(format)})`), withRoots.problems.join('\n'));
  assert.deepEqual(reach([join(WEB, 'index.html')], read).problems, [], 'the page alone does not load the orphan');
});

test('self-test: roots are index.html plus every .js under web/shared and web/look, nested directories included; .css is not a root', () => {
  const listed = (dir) => (dir.endsWith('shared') ? [join(dir, 'a.js'), join(dir, 'kin', 'b.js')] : dir.endsWith('look') ? [] : []);
  assert.deepEqual(roots(listed), [join(WEB, 'index.html'), join(WEB, 'shared', 'a.js'), join(WEB, 'shared', 'kin', 'b.js')]);
  const real = roots();
  assert.ok(real.includes(join(WEB, 'shared', 'units.js')), 'the real walk starts from web/shared/units.js');
  assert.ok(!real.some((f) => f.endsWith('.css')), 'the real walk starts from no stylesheet');
});

test('self-test: a transitive reach into the kit, and one into control/ui.js, is named with its chain', () => {
  const files = {
    [join(WEB, 'index.html')]: '<script type="module" src="./main.js"></script>',
    [join(WEB, 'main.js')]: "import './b.js';\nimport '../web/control/ui.js';\n",
    [join(WEB, 'b.js')]: "import x from 'hwc/ui/index.js';\n",
    [join(WEB, 'control', 'ui.js')]: '',
    [join(HWC, 'ui', 'index.js')]: '',
  };
  const read = (f) => files[f] ?? null;
  const { problems } = reach([join(WEB, 'index.html')], read);
  const kit = relative(ROOT, join(HWC, 'ui', 'index.js'));
  assert.ok(problems.includes(`reaches ${kit} (web/index.html -> web/main.js -> web/b.js -> ${kit})`), problems.join('\n'));
  assert.ok(problems.some((p) => p.startsWith('reaches web/control/ui.js')), problems.join('\n'));
});

test('self-test: the scan sees static, side-effect, export-from and literal dynamic imports, and nothing in comments or strings', () => {
  const sample = "import { a } from './a.js';\nimport './side.js';\nexport { b } from '../b/c.js';\n// import g from './commented.js';\nconst s = 'import h from \"./str.js\"';\nconst m = await import('./d.js');\nconst t = await import(`./e.js`);\n";
  assert.deepEqual(specs(sample), ['./a.js', './side.js', '../b/c.js', './d.js', './e.js']);
});

test('self-test: a dynamic import with a computed specifier fails, named with its file and the position of the import', () => {
  const src = "const a = 1;\nconst m = await import(`./pages/${name}.js`);\n";
  assert.throws(() => specs(src, 'web/x.js'), /^Error: web\/x\.js:2:17: a dynamic import with a computed specifier/);
  assert.throws(() => specs("import(name)", 'y.js'), /^Error: y\.js:1:1: a dynamic import/);
  assert.throws(() => specs("import('./a' + b)", 'z.js'), /^Error: z\.js:1:1: a dynamic import/);
  assert.throws(() => specs('const m = await import(/* @vite-ignore */ url);', 'v.js'), /v\.js:1:17: a dynamic import/, 'an in-file marker is no exemption');
  assert.deepEqual(specs('const m = await import(url);', 'v.js', true), [], 'a RUNTIME_URL file: not followed, not refused');
  const files = { [join(WEB, 'index.html')]: '<script type="module" src="./m.js"></script>', [join(WEB, 'm.js')]: "await import(p);\n" };
  assert.throws(() => reach([join(WEB, 'index.html')], (f) => files[f] ?? null), /m\.js:1:7: a dynamic import with a computed specifier/);
});

test('self-test: entries reads the module scripts in any attribute order and quoting; a classic script is not an entry', () => {
  const page = join(WEB, 'index.html');
  const html = '<script src="./a.js" type="module"></script>\n<script type="module" src="./b.js"></script>\n'
    + "<script src='./classic.js'></script>\n<script type='module' defer src='./c.js'></script>\n<script type=\"module\"\n  src=\"/d.js\"></script>";
  assert.deepEqual(entries(html, page), [join(WEB, 'a.js'), join(WEB, 'b.js'), join(WEB, 'c.js'), join(WEB, 'd.js')]);
});

test('RUNTIME_URL names only files that exist and still load a computed import', () => {
  for (const [name, why] of RUNTIME_URL) {
    const file = name.startsWith('hwc/') ? join(HWC, name.slice(4)) : join(ROOT, name);
    const src = readFileSync(file, 'utf8');
    assert.ok(why, `${name}: give the reason`);
    assert.throws(() => specs(src, name), /computed specifier/, `${name} has no computed import any more: drop it from RUNTIME_URL`);
  }
});
