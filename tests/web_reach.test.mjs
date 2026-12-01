// The reach check (the agent page, read-only): what web/index.html loads, transitively (its module scripts, inline or external, the ES
// imports of each module, hwc/… through hwc's web modules), never reaches the ui kit (hwc/web/ui/, its top-level directory only) nor
// web/control/ui.js (which re-exports the kit). The walk also starts from every JS module under web/shared and web/look, imported or
// not: a shipped file nothing imports is still served. Imports are read by es-module-lexer, a real parser: comments and strings are
// not code; a dynamic import whose specifier is computed is refused unless RUNTIME_URL names its expression (the walk cannot follow it).
// Every path is compared by its real path (symlinks resolved), so a file reaching the kit through the .hwc-web link is the kit.
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { init, parse } from 'es-module-lexer';

await init;

/** The real path of p: the longest existing ancestor resolved through its symlinks, the rest appended (so a path under a symlink
 *  that does not exist yet still names the real directory it would be in). */
export function real(p) {
  let rest = '';
  let cur = p;
  while (!existsSync(cur)) {
    const parent = dirname(cur);
    if (parent === cur) return p;
    rest = join(basename(cur), rest);
    cur = parent;
  }
  return join(realpathSync(cur), rest);
}

const ROOT = real(fileURLToPath(new URL('..', import.meta.url)));
const WEB = join(ROOT, 'web');
const HWC = real(process.env.HWC_WEB ?? join(ROOT, '.hwc-web')); // hwc's web modules (tools/node-test.sh sets it; lint.sh links .hwc-web)
const KIT = join(HWC, 'ui') + sep;
const CONTROL_UI = real(join(WEB, 'control', 'ui.js'));
const rel = (/** @type {string} */ f) => relative(ROOT, f);

/** line:column (1-based) of an offset in a source. */
const at = (src, off) => {
  const before = src.slice(0, off).split('\n');
  return `${before.length}:${before.at(-1).length + 1}`;
};

/** The computed dynamic imports a file loads on purpose, by file (hwc's files as hwc/<path>): each allowed expression (the argument
 *  text after its leading comments) with how many the file has and why. The walk does not follow those imports; any other computed
 *  import in the file fails. */
export const RUNTIME_URL = new Map([
  ['hwc/shared/simplify.js', new Map([['url', { count: 1, why: 'loads meshoptimizer from a CDN at run time' }]])],
]);
const allowedFor = (/** @type {string} */ name) => new Set(RUNTIME_URL.get(name)?.keys() ?? []);
const nameOf = (/** @type {string} */ f) => (f.startsWith(HWC) ? `hwc/${relative(HWC, f)}` : rel(f));

/** The argument text of a dynamic import (between its parentheses), without the comments before and after it. */
function argText(src, i) {
  return src.slice(i.dynamicStart + 1, i.importEnd - 1)
    .replace(/^(\s|\/\*[\s\S]*?\*\/|\/\/[^\n]*)*/, '')
    .replace(/(\s|\/\*[\s\S]*?\*\/|\/\/[^\n]*)*$/, '');
}
const isComputed = (/** @type {any} */ i) => i.type === 'dynamic' && (i.specifier === undefined || i.glob);

/** The module specifiers of a source: static imports, export-from, literal dynamic imports (bare names included). A dynamic import
 *  whose specifier is computed (import(x), import(`./a/${b}.js`)) throws, named with its file and position, unless its argument text
 *  is in allowed (the RUNTIME_URL expressions of that file): then it is not followed. */
export function specs(src, name = 'source', allowed = new Set()) {
  const [imports] = parse(src);
  const out = [];
  for (const i of imports) {
    if (i.type === 'import-meta') continue;
    if (isComputed(i)) {
      if (allowed.has(argText(src, i))) continue;
      throw new Error(`${name}:${at(src, i.importStart)}: a dynamic import with a computed specifier; the reach check follows only import('<literal>'); a file that loads a runtime URL on purpose names its expression in RUNTIME_URL with its reason`);
    }
    out.push(i.specifier);
  }
  return out;
}

/** The argument text of every computed dynamic import in a source (what RUNTIME_URL names). */
export function computedExprs(src) {
  const [imports] = parse(src);
  return imports.filter(isComputed).map((i) => argText(src, i));
}

/** The file a specifier names (real path), or null for a bare package (three) and a URL. */
export function target(from, spec) {
  if (spec.startsWith('./') || spec.startsWith('../')) return real(resolve(dirname(from), spec));
  if (spec.startsWith('hwc/') || spec.startsWith('/hwc/')) return real(resolve(HWC, spec.replace(/^\/?hwc\//, '')));
  if (spec.startsWith('/')) return real(resolve(WEB, spec.slice(1)));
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

/** The module scripts of an HTML page: {src} for an external one, {body} for an inline one. The tag, its attribute names and the
 *  type value match in any case; a classic script is not a module script. */
export function scripts(html) {
  const out = [];
  for (const [, attrs, body] of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script\s*>/gi)) {
    const a = attrsOf(attrs);
    if (a.type?.toLowerCase() !== 'module') continue;
    out.push(a.src == null ? { body } : { src: a.src });
  }
  return out;
}

/** The files of an HTML page's external module scripts. */
export function entries(html, page) {
  return scripts(html).flatMap((s) => (s.src == null ? [] : [target(page, s.src) ?? resolve(dirname(page), s.src)]));
}

/** The walk's roots: the agent page, and every JS module under web/shared and web/look (jsUnder lists a directory's modules). */
export function roots(jsUnder = listJs) {
  return [join(WEB, 'index.html'), ...['shared', 'look'].flatMap((d) => jsUnder(join(WEB, d)))];
}

/** Every .js and .mjs file under dir, through symlinked directories too. A symlink back to an ancestor is named, not skipped. */
export function listJs(dir, chain = []) {
  if (!existsSync(dir)) return [];
  const here = realpathSync(dir);
  if (chain.includes(here)) throw new Error(`${dir}: a symlinked directory loops back to ${here}`);
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return listJs(p, [...chain, here]);
    return /\.m?js$/.test(name) ? [p] : [];
  });
}

/** The source of a file, or null when it is not a file (a directory, a missing path). */
export function readSource(f) {
  return existsSync(f) && statSync(f).isFile() ? readFileSync(f, 'utf8') : null;
}

/** Every file reached from the starts (read(file) -> source or null), the chain that first reached each, and the problems: a
 *  missing file or a non-file src, an import outside the repo and hwc, and a reached ui-kit file or web/control/ui.js. */
export function reach(starts, read = readSource) {
  const seen = new Map(); // file -> the file that first loaded it (null for a start)
  const problems = [];
  const todo = starts.map((s) => [s, null, null]); // [file, the file that loads it, how it is loaded]
  while (todo.length) {
    const [file, from, how] = todo.shift();
    if (seen.has(file)) continue;
    seen.set(file, from);
    const src = read(file);
    if (src == null) { problems.push(from ? `${rel(from)} ${how}: ${rel(file)} is not a file` : `${rel(file)} is not a file`); continue; }
    const next = []; // [target or null for a bare name, how it is loaded]
    if (file.endsWith('.html')) {
      for (const s of scripts(src)) {
        if (s.body != null) {
          for (const spec of specs(s.body, `${rel(file)} (an inline module script)`)) next.push([target(file, spec), `imports "${spec}"`]);
        } else if (s.src === '') {
          problems.push(`${rel(file)} src="": an empty src loads nothing`);
        } else {
          next.push([target(file, s.src) ?? resolve(dirname(file), s.src), `src="${s.src}"`]);
        }
      }
    } else {
      for (const spec of specs(src, rel(file), allowedFor(nameOf(file)))) next.push([target(file, spec), `imports "${spec}"`]);
    }
    for (const [t, via] of next) {
      if (t == null) continue;
      if (!t.startsWith(ROOT) && !t.startsWith(HWC)) { problems.push(`${rel(file)} ${via}: outside the repo and hwc`); continue; }
      todo.push([t, file, via]);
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

test('self-test: listJs follows a symlinked directory, takes .js and .mjs, and names a symlink loop', () => {
  const tmp = mkdtempSync(join(tmpdir(), 'reach-listjs-'));
  try {
    const shared = join(tmp, 'shared');
    mkdirSync(join(shared, 'kin'), { recursive: true });
    mkdirSync(join(tmp, 'other'));
    for (const f of [join(shared, 'a.js'), join(shared, 'kin', 'b.mjs'), join(shared, 'c.css'), join(tmp, 'other', 'd.js')]) writeFileSync(f, '');
    symlinkSync(join(tmp, 'other'), join(shared, 'linked'));
    assert.deepEqual(listJs(shared).map((f) => relative(tmp, f)).sort(), ['shared/a.js', 'shared/kin/b.mjs', 'shared/linked/d.js']);
    symlinkSync(shared, join(shared, 'kin', 'loop'));
    assert.throws(() => listJs(shared), /kin\/loop: a symlinked directory loops back to /);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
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

test('self-test: a web file reaching the kit through the .hwc-web symlink path is caught, by its real path', () => {
  const kitFile = join(HWC, 'ui', 'format.js');
  const files = {
    [join(WEB, 'index.html')]: '<script type="module" src="./main.js"></script>',
    [join(WEB, 'main.js')]: "import '../.hwc-web/ui/format.js';\n",
    [kitFile]: '',
  };
  const { problems } = reach([join(WEB, 'index.html')], (f) => files[f] ?? null);
  assert.deepEqual(problems, [`reaches ${rel(kitFile)} (web/index.html -> web/main.js -> ${rel(kitFile)})`]);
  assert.equal(target(join(WEB, 'main.js'), '../.hwc-web/ui/format.js'), kitFile);
});

test('self-test: an inline module script is walked with its imports resolved from the page; a classic inline script is not', () => {
  const files = {
    [join(WEB, 'index.html')]: "<script type=\"module\">import { show } from 'hwc/ui/format.js';\nimport './b.js';\n</script>\n<script>import x from 'hwc/ui/other.js';</script>",
    [join(WEB, 'b.js')]: '',
    [join(HWC, 'ui', 'format.js')]: '',
  };
  const { seen, problems } = reach([join(WEB, 'index.html')], (f) => files[f] ?? null);
  assert.ok(seen.has(join(WEB, 'b.js')), 'the inline import ./b.js is walked');
  assert.deepEqual(problems, [`reaches ${rel(join(HWC, 'ui', 'format.js'))} (web/index.html -> ${rel(join(HWC, 'ui', 'format.js'))})`]);
});

test('self-test: the tag, the attribute names and the module type match in any case', () => {
  const html = '<SCRIPT TYPE="MODULE" SRC="./Up.js"></SCRIPT>\n<Script Type=Module src=./m.js></Script>\n<script type="Module">import "./n.js";</script>\n<script TYPE="text/javascript" src="./classic.js"></script>';
  assert.deepEqual(scripts(html), [{ src: './Up.js' }, { src: './m.js' }, { body: 'import "./n.js";' }]);
  assert.deepEqual(entries(html, join(WEB, 'index.html')), [join(WEB, 'Up.js'), join(WEB, 'm.js')]);
});

test('self-test: an empty src and a src that is a directory are problems named with the page and the src, not a throw', () => {
  const page = join(WEB, 'index.html');
  const files = { [page]: '<script type="module" src=""></script>\n<script type="module" src="./"></script>' };
  assert.equal(readSource(WEB), null, 'a directory is not a file');
  assert.deepEqual(reach([page], (f) => files[f] ?? null).problems, [
    'web/index.html src="": an empty src loads nothing',
    'web/index.html src="./": web is not a file',
  ]);
});

test('self-test: the scan sees static, side-effect, export-from and literal dynamic imports, and nothing in comments or strings', () => {
  const sample = "import { a } from './a.js';\nimport './side.js';\nexport { b } from '../b/c.js';\n// import g from './commented.js';\nconst s = 'import h from \"./str.js\"';\nconst m = await import('./d.js');\nconst t = await import(`./e.js`);\n";
  assert.deepEqual(specs(sample), ['./a.js', './side.js', '../b/c.js', './d.js', './e.js']);
});

test('self-test: a dynamic import with a computed specifier fails, named with its file and the position of the import', () => {
  const src = "const a = 1;\nconst m = await import(`./pages/${name}.js`);\n";
  assert.throws(() => specs(src, 'web/x.js'), /^Error: web\/x\.js:2:17: a dynamic import with a computed specifier/);
  assert.throws(() => specs('import(name)', 'y.js'), /^Error: y\.js:1:1: a dynamic import/);
  assert.throws(() => specs("import('./a' + b)", 'z.js'), /^Error: z\.js:1:1: a dynamic import/);
  assert.throws(() => specs('const m = await import(/* @vite-ignore */ url);', 'v.js'), /v\.js:1:17: a dynamic import/, 'an in-file marker is no exemption');
  const files = { [join(WEB, 'index.html')]: '<script type="module" src="./m.js"></script>', [join(WEB, 'm.js')]: 'await import(p);\n' };
  assert.throws(() => reach([join(WEB, 'index.html')], (f) => files[f] ?? null), /m\.js:1:7: a dynamic import with a computed specifier/);
});

test('self-test: an allowed computed import is skipped by its exact expression; any other computed import in the file fails', () => {
  assert.deepEqual(specs('const m = await import(/* @vite-ignore */ url);', 'v.js', new Set(['url'])), []);
  assert.throws(() => specs('await import(/* @vite-ignore */ url);\nawait import(other);', 'v.js', new Set(['url'])), /^Error: v\.js:2:7: a dynamic import/);
  assert.throws(() => specs('await import(urls);', 'v.js', new Set(['url'])), /^Error: v\.js:1:7: a dynamic import/, 'a longer name is not the allowed one');
  assert.deepEqual(computedExprs('await import(/* @vite-ignore */ url);\nimport(a + b);'), ['url', 'a + b'], 'the argument text, comments removed');
});

test('self-test: entries reads the module scripts in any attribute order and quoting; a classic script is not an entry', () => {
  const page = join(WEB, 'index.html');
  const html = '<script src="./a.js" type="module"></script>\n<script type="module" src="./b.js"></script>\n'
    + "<script src='./classic.js'></script>\n<script type='module' defer src='./c.js'></script>\n<script type=\"module\"\n  src=\"/d.js\"></script>";
  assert.deepEqual(entries(html, page), [join(WEB, 'a.js'), join(WEB, 'b.js'), join(WEB, 'c.js'), join(WEB, 'd.js')]);
});

test('RUNTIME_URL: each file exists, each allowed expression has a reason and occurs exactly as many times as declared, and nothing else is allowed', () => {
  for (const [name, allowed] of RUNTIME_URL) {
    const file = name.startsWith('hwc/') ? join(HWC, name.slice(4)) : join(ROOT, name);
    const src = readFileSync(file, 'utf8');
    assert.ok(allowed.size > 0, `${name}: no allowed import: drop it from RUNTIME_URL`);
    for (const [expr, { count, why }] of allowed) {
      assert.ok(why, `${name} "${expr}": give the reason`);
      const found = computedExprs(src).filter((e) => e === expr).length;
      assert.equal(found, count, `${name}: "${expr}" occurs ${found} times, declared ${count}`);
    }
    specs(src, name, allowedFor(name)); // every computed import the file has beyond those throws here
  }
});
