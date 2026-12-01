// The reach check (the agent page, read-only): what web/index.html loads, transitively (its module script, the ES imports of each
// module, hwc/… through hwc's web modules), never reaches the ui kit (hwc/web/ui/, its top-level directory only) nor
// web/control/ui.js (which re-exports the kit). Imports are read by es-module-lexer, a real parser: comments and strings are not code.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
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

/** The module specifiers of a source: static imports, export-from, literal dynamic imports (bare names included). */
export function specs(src) {
  const [imports] = parse(src);
  return imports.filter((i) => i.type !== 'import-meta').map((i) => i.specifier).filter((n) => typeof n === 'string');
}

/** The file a specifier names, or null for a bare package (three) and a URL. */
export function target(from, spec) {
  if (spec.startsWith('./') || spec.startsWith('../')) return resolve(dirname(from), spec);
  if (spec.startsWith('hwc/') || spec.startsWith('/hwc/')) return resolve(HWC, spec.replace(/^\/?hwc\//, ''));
  if (spec.startsWith('/')) return resolve(WEB, spec.slice(1));
  return null;
}

/** The module scripts of an HTML page, as files. */
export function entries(html, page) {
  return [...html.matchAll(/<script\b[^>]*\btype="module"[^>]*\bsrc="([^"]+)"/g)].map((m) => target(page, m[1]) ?? resolve(dirname(page), m[1]));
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
    for (const spec of specs(src)) {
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

test('the agent page (web/index.html and its module graph) reaches no ui-kit module', () => {
  const { seen, problems } = reach([join(WEB, 'index.html')]);
  assert.ok(seen.size > 5, `the walk from index.html found ${seen.size} files: it is blind`);
  assert.ok(seen.has(join(HWC, 'agent.js')), 'the walk does not reach hwc/agent.js from web/main.js');
  assert.deepEqual(problems, [], problems.join('\n'));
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

test('self-test: the scan sees static, side-effect, export-from and dynamic imports, and nothing in comments or strings', () => {
  const sample = "import { a } from './a.js';\nimport './side.js';\nexport { b } from '../b/c.js';\n// import g from './commented.js';\nconst s = 'import h from \"./str.js\"';\nconst m = await import('./d.js');\n";
  assert.deepEqual(specs(sample), ['./a.js', './side.js', '../b/c.js', './d.js']);
});
