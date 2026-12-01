// The reach check (the agent page, read-only): what web/index.html loads, transitively (its module scripts, inline or external, the ES
// imports of each module, bare names through the page's importmap, hwc/… through hwc's web modules), never reaches the ui kit
// (hwc/web/ui/, its top-level directory only) nor web/control/ui.js (which re-exports the kit). The walk also starts from every JS
// module under web/shared and web/look, imported or not: a shipped file nothing imports is still served. Pages are parsed by parse5 (the
// WHATWG HTML parser jsdom uses: comments, attribute quoting and tag case are its business); imports are read by es-module-lexer, a real
// parser too. A dynamic import whose specifier is computed is refused unless RUNTIME_URL names its expression (the walk cannot follow it).
// Every path is compared by its real path (symlinks resolved), roots included, so a file reaching the kit through a link is the kit.
// The checks are a factory over one tree (checker({root, hwc})): the real repo here, and temporary trees with real symlinks in the self-tests.
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { init, parse } from 'es-module-lexer';
import { parse as parseHtml } from 'parse5';

await init;

/** The real path of p: the longest existing ancestor resolved through its symlinks, the rest appended (so a path under a symlink
 *  that does not exist yet still names the real directory it would be in). */
function real(p) {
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

/** p is dir or inside it: a sibling whose name starts with dir's name (repo-x next to repo) is not inside. */
const under = (p, dir) => p === dir || p.startsWith(dir + sep);
const asciiLower = (s) => s.replace(/[A-Z]+/g, (m) => m.toLowerCase());
const URL_SPEC = /^[a-z][a-z0-9+.-]*:/i;

/** line:column (1-based) of an offset in a source. */
const at = (src, off) => {
  const before = src.slice(0, off).split('\n');
  return `${before.length}:${before.at(-1).length + 1}`;
};

/** The computed dynamic imports a file loads on purpose, by file (hwc's files as hwc/<path>): each allowed expression (the argument
 *  text after its leading comments) with how many the file has and why. The walk does not follow those imports; any other computed
 *  import in the file fails. */
const RUNTIME_URL = new Map([
  ['hwc/shared/simplify.js', new Map([['url', { count: 1, why: 'loads meshoptimizer from a CDN at run time' }]])],
]);
const allowedFor = (/** @type {string} */ name) => new Set(RUNTIME_URL.get(name)?.keys() ?? []);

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
function specs(src, name = 'source', allowed = new Set()) {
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
function computedExprs(src) {
  const [imports] = parse(src);
  return imports.filter(isComputed).map((i) => argText(src, i));
}

/** The script elements of an HTML page, parsed by parse5: {type, src, body}, type ASCII-lower-cased ('' when absent), src undefined
 *  when the attribute is absent, body the text of the element. */
function htmlScripts(html) {
  const out = [];
  const walk = (/** @type {any} */ node) => {
    if (node.nodeName === 'script') {
      const attr = (/** @type {string} */ n) => node.attrs.find((a) => a.name === n)?.value;
      const body = node.childNodes.filter((/** @type {any} */ c) => c.nodeName === '#text').map((/** @type {any} */ c) => c.value).join('');
      out.push({ type: asciiLower(attr('type') ?? ''), src: attr('src'), body });
    }
    for (const c of node.childNodes ?? []) walk(c);
  };
  walk(parseHtml(html));
  return out;
}

/** The module scripts of an HTML page: {src} for an external one, {body} for an inline one. A classic script is not a module script. */
function scripts(html) {
  return htmlScripts(html).filter((s) => s.type === 'module').map((s) => (s.src === undefined ? { body: s.body } : { src: s.src }));
}

/** The imports map of a page's importmap (none: {}; more than one, or not JSON: an error naming the page). */
function importMap(html, page) {
  const maps = htmlScripts(html).filter((s) => s.type === 'importmap');
  if (maps.length > 1) throw new Error(`${page}: more than one importmap`);
  if (maps.length === 0) return {};
  try {
    return JSON.parse(maps[0].body).imports ?? {};
  } catch (e) {
    throw new Error(`${page}: the importmap is not JSON (${/** @type {Error} */ (e).message})`);
  }
}

/** A bare specifier through an importmap: the mapped value, or null when no key matches (an exact key, else the longest key ending
 *  in '/' that prefixes the specifier). */
function mapSpec(spec, imports) {
  if (Object.hasOwn(imports, spec)) return imports[spec];
  const prefix = Object.keys(imports).filter((k) => k.endsWith('/') && spec.startsWith(k)).sort((a, b) => b.length - a.length)[0];
  return prefix === undefined ? null : imports[prefix] + spec.slice(prefix.length);
}

/** Every .js and .mjs file under dir, through symlinked directories too. A symlink back to an ancestor is named, not skipped. */
function listJs(dir, chain = []) {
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
function readSource(f) {
  return existsSync(f) && statSync(f).isFile() ? readFileSync(f, 'utf8') : null;
}

/** The reach check bound to one tree: root is its repo, hwc its hwc web directory (the real repo: .hwc-web, or HWC_WEB). */
function checker({ root, hwc }) {
  const ROOT = real(root);
  const WEB = join(ROOT, 'web');
  const HWC = real(hwc);
  const KIT = join(HWC, 'ui');
  const CONTROL_UI = real(join(WEB, 'control', 'ui.js'));
  const rel = (/** @type {string} */ f) => relative(ROOT, f);
  const nameOf = (/** @type {string} */ f) => (under(f, HWC) ? `hwc/${relative(HWC, f)}` : rel(f));
  /** Files the walk reports when reached (a file under the kit, web/control/ui.js); the walk still follows them. */
  const reportable = (/** @type {string} */ f) => under(f, KIT) || f === CONTROL_UI;

  /** The file a relative, absolute or /hwc/ path names (real path); null for a bare name. */
  function target(from, spec) {
    if (spec.startsWith('./') || spec.startsWith('../')) return real(resolve(dirname(from), spec));
    if (spec.startsWith('/hwc/')) return real(resolve(HWC, spec.slice('/hwc/'.length)));
    if (spec.startsWith('/')) return real(resolve(WEB, spec.slice(1)));
    return null;
  }

  /** Where an import of file goes: {file} to follow, {problem} to report, {} for a URL (not followed). A bare name goes through the
   *  page's importmap; a URL-mapped value is not followed; an unmapped name is a problem naming the file and the specifier. */
  function edge(from, spec, imports) {
    if (URL_SPEC.test(spec)) return { problem: `${rel(from)} imports "${spec}": outside the repo and hwc` };
    if (spec.startsWith('./') || spec.startsWith('../') || spec.startsWith('/')) return { file: target(from, spec) };
    const mapped = mapSpec(spec, imports);
    if (mapped === null) return { problem: `${rel(from)} imports "${spec}": the importmap of web/index.html does not map it` };
    if (URL_SPEC.test(mapped)) return {};
    const file = target(join(WEB, 'index.html'), mapped);
    return file ? { file } : { problem: `${rel(from)} imports "${spec}": the importmap maps it to "${mapped}", which is neither a path nor a URL` };
  }

  /** Every file reached from the starts (read(file) -> source or null), the chain that first reached each, and the problems: a
   *  missing file or a non-file src, an import outside the repo and hwc, an unmapped bare name, and a reached ui-kit file or
   *  web/control/ui.js. */
  function reach(starts, read = readSource) {
    const page = join(WEB, 'index.html');
    const imports = importMap(read(page) ?? '', rel(page));
    const seen = new Map(); // file -> the file that first loaded it (null for a start)
    const problems = [];
    const todo = starts.map((s) => [s, null, null]); // [file, the file that loads it, how it is loaded]
    while (todo.length) {
      const [file, from, how] = todo.shift();
      if (seen.has(file)) continue;
      seen.set(file, from);
      const src = read(file);
      if (src == null) { problems.push(from ? `${rel(from)} ${how}: ${rel(file)} is not a file` : `${rel(file)} is not a file`); continue; }
      const found = []; // [file, how]
      const note = (/** @type {any} */ r, /** @type {string} */ via) => {
        if (r.problem) problems.push(r.problem);
        else if (r.file) found.push([r.file, via]);
      };
      if (file.endsWith('.html')) {
        for (const s of scripts(src)) {
          if (s.body != null) {
            for (const spec of specs(s.body, `${rel(file)} (an inline module script)`)) note(edge(file, spec, imports), `imports "${spec}"`);
          } else if (s.src === '') {
            problems.push(`${rel(file)} src="": an empty src loads nothing`);
          } else if (URL_SPEC.test(s.src)) {
            problems.push(`${rel(file)} src="${s.src}": outside the repo and hwc`);
          } else {
            found.push([target(file, s.src) ?? resolve(dirname(file), s.src), `src="${s.src}"`]);
          }
        }
      } else {
        for (const spec of specs(src, rel(file), allowedFor(nameOf(file)))) note(edge(file, spec, imports), `imports "${spec}"`);
      }
      for (const [t, via] of found) {
        if (!under(t, ROOT) && !under(t, HWC) && !reportable(t)) { problems.push(`${rel(file)} ${via}: outside the repo and hwc`); continue; }
        todo.push([t, file, via]);
      }
    }
    for (const f of seen.keys()) {
      if (!reportable(f)) continue;
      const chain = [];
      for (let p = f; p; p = seen.get(p) ?? null) chain.unshift(rel(p));
      problems.push(`reaches ${rel(f)} (${chain.join(' -> ')})`);
    }
    return { seen, problems };
  }

  /** The walk's roots: the agent page, and every JS module under web/shared and web/look, each by its real path (a symlink to a kit
   *  file is the kit file). */
  function roots(jsUnder = listJs) {
    return [join(WEB, 'index.html'), ...['shared', 'look'].flatMap((d) => jsUnder(join(WEB, d)))].map((f) => real(f));
  }

  /** The files of an HTML page's external module scripts. */
  function entries(html, page) {
    return scripts(html).flatMap((s) => (s.src == null ? [] : [target(page, s.src) ?? resolve(dirname(page), s.src)]));
  }

  return { ROOT, WEB, HWC, KIT, CONTROL_UI, rel, target, edge, reach, roots, entries };
}

/** The problems of a RUNTIME_URL map against the tree c: each file exists, each allowed expression has a non-empty reason and occurs
 *  exactly as many times as declared, and no other computed import is in the file. */
function runtimeProblems(map, c) {
  const out = [];
  for (const [name, allowed] of map) {
    const src = readSource(name.startsWith('hwc/') ? join(c.HWC, name.slice(4)) : join(c.ROOT, name));
    if (src == null) { out.push(`${name}: not a file`); continue; }
    if (allowed.size === 0) out.push(`${name}: no allowed import: drop it from RUNTIME_URL`);
    for (const [expr, { count, why }] of allowed) {
      if (typeof why !== 'string' || why.trim() === '') out.push(`${name} "${expr}": give the reason`);
      const found = computedExprs(src).filter((e) => e === expr).length;
      if (found !== count) out.push(`${name}: "${expr}" occurs ${found} times, declared ${count}`);
    }
    // The honesty guard: the walk does not follow a file it does not reach, so its computed imports are checked here too: a computed
    // import the declarations do not name fails even in a file nothing imports.
    try { specs(src, name, new Set(allowed.keys())); } catch (e) { out.push(/** @type {Error} */ (e).message); }
  }
  return out;
}

const C = checker({ root: fileURLToPath(new URL('..', import.meta.url)), hwc: process.env.HWC_WEB ?? join(fileURLToPath(new URL('..', import.meta.url)), '.hwc-web') });
const { WEB, HWC, KIT, CONTROL_UI, ROOT } = C;
const IMPORTMAP = '<script type="importmap">{ "imports": { "hwc/": "/hwc/" } }</script>';

/** A real tree under os.tmpdir(), removed after body: repo/ (the root), with repo/web/control a symlink out of the root (to
 *  elsewhere/control) and repo/.hwc-web a symlink to hwc/web (which holds ui/). files: {path under the tree: text}. body gets the
 *  checker of the tree and the tree's directory, and may add links of its own. */
function withTree(files, body) {
  const tmp = mkdtempSync(join(tmpdir(), 'reach-'));
  try {
    const repo = join(tmp, 'repo');
    mkdirSync(join(repo, 'web'), { recursive: true });
    mkdirSync(join(tmp, 'elsewhere', 'control'), { recursive: true });
    mkdirSync(join(tmp, 'hwc', 'web', 'ui'), { recursive: true });
    symlinkSync(join(tmp, 'elsewhere', 'control'), join(repo, 'web', 'control'));
    symlinkSync(join(tmp, 'hwc', 'web'), join(repo, '.hwc-web'));
    for (const [p, text] of Object.entries(files)) {
      mkdirSync(dirname(join(tmp, p)), { recursive: true });
      writeFileSync(join(tmp, p), text);
    }
    return body(checker({ root: repo, hwc: join(repo, '.hwc-web') }), tmp);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}

test('the agent page (web/index.html, its module graph, and every web/shared and web/look module) reaches no ui-kit module', () => {
  const { seen, problems } = C.reach(C.roots());
  assert.ok(seen.size > 5, `the walk from index.html found ${seen.size} files: it is blind`);
  assert.ok(seen.has(join(HWC, 'agent.js')), 'the walk does not reach hwc/agent.js from web/main.js');
  assert.deepEqual(problems, [], problems.join('\n'));
});

test('self-test: an unimported web/shared module that imports the kit is caught; the same file is clean when it is not a root', () => {
  const orphan = join(WEB, 'shared', 'orphan.js');
  const format = join(HWC, 'ui', 'format.js');
  const files = {
    [join(WEB, 'index.html')]: `${IMPORTMAP}<script type="module" src="./main.js"></script>`,
    [join(WEB, 'main.js')]: '',
    [orphan]: "import { show } from 'hwc/ui/format.js';\n",
    [format]: '',
  };
  const read = (/** @type {string} */ f) => files[f] ?? null;
  const withRoots = C.reach(C.roots((dir) => (dir.endsWith('shared') ? [orphan] : [])), read);
  assert.ok(withRoots.problems.includes(`reaches ${C.rel(format)} (${C.rel(orphan)} -> ${C.rel(format)})`), withRoots.problems.join('\n'));
  assert.deepEqual(C.reach([join(WEB, 'index.html')], read).problems, [], 'the page alone does not load the orphan');
});

test('self-test: roots are index.html plus every .js under web/shared and web/look, nested directories included; .css is not a root', () => {
  const listed = (/** @type {string} */ dir) => (dir.endsWith('shared') ? [join(dir, 'a.js'), join(dir, 'kin', 'b.js')] : []);
  assert.deepEqual(C.roots(listed), [join(WEB, 'index.html'), join(WEB, 'shared', 'a.js'), join(WEB, 'shared', 'kin', 'b.js')]);
  const real_ = C.roots();
  assert.ok(real_.includes(join(WEB, 'shared', 'units.js')), 'the real walk starts from web/shared/units.js');
  assert.ok(!real_.some((f) => f.endsWith('.css')), 'the real walk starts from no stylesheet');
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
    [join(WEB, 'index.html')]: `${IMPORTMAP}<script type="module" src="./main.js"></script>`,
    [join(WEB, 'main.js')]: "import './b.js';\nimport '../web/control/ui.js';\n",
    [join(WEB, 'b.js')]: "import x from 'hwc/ui/index.js';\n",
    [join(WEB, 'control', 'ui.js')]: '',
    [join(HWC, 'ui', 'index.js')]: '',
  };
  const { problems } = C.reach([join(WEB, 'index.html')], (f) => files[f] ?? null);
  const kit = C.rel(join(HWC, 'ui', 'index.js'));
  assert.ok(problems.includes(`reaches ${kit} (web/index.html -> web/main.js -> web/b.js -> ${kit})`), problems.join('\n'));
  assert.ok(problems.some((p) => p.startsWith('reaches web/control/ui.js')), problems.join('\n'));
});

test('self-test: an inline module script is walked with its imports resolved from the page; a classic inline script is not', () => {
  const files = {
    [join(WEB, 'index.html')]: `${IMPORTMAP}<script type="module">import { show } from 'hwc/ui/format.js';\nimport './b.js';\n</script>\n<script>import x from 'hwc/ui/other.js';</script>`,
    [join(WEB, 'b.js')]: '',
    [join(HWC, 'ui', 'format.js')]: '',
  };
  const { seen, problems } = C.reach([join(WEB, 'index.html')], (f) => files[f] ?? null);
  assert.ok(seen.has(join(WEB, 'b.js')), 'the inline import ./b.js is walked');
  assert.deepEqual(problems, [`reaches ${C.rel(join(HWC, 'ui', 'format.js'))} (web/index.html -> ${C.rel(join(HWC, 'ui', 'format.js'))})`]);
});

test('self-test: the tag, the attribute names and the module type match in any case; a classic script is not a module', () => {
  const html = '<SCRIPT TYPE="MODULE" SRC="./Up.js"></SCRIPT>\n<Script Type=Module src=./m.js></Script>\n<script type="Module">import "./n.js";</script>\n<script TYPE="text/javascript" src="./classic.js"></script>';
  assert.deepEqual(scripts(html), [{ src: './Up.js' }, { src: './m.js' }, { body: 'import "./n.js";' }]);
  assert.deepEqual(C.entries(html, join(WEB, 'index.html')), [join(WEB, 'Up.js'), join(WEB, 'm.js')]);
});

test('self-test: an empty src and a src that is a directory are problems named with the page and the src, not a throw', () => {
  const page = join(WEB, 'index.html');
  const files = { [page]: '<script type="module" src=""></script>\n<script type="module" src="./"></script>' };
  assert.equal(readSource(WEB), null, 'a directory is not a file');
  assert.deepEqual(C.reach([page], (f) => files[f] ?? null).problems, [
    'web/index.html src="": an empty src loads nothing',
    'web/index.html src="./": web is not a file',
  ]);
});

test('self-test (a real tree): web/control is a symlink out of the root; a page loading it reaches control/ui.js through the link', () => {
  withTree({
    'repo/web/index.html': '<script type="module" src="./control/ui.js"></script>',
    'elsewhere/control/ui.js': '',
  }, (c) => {
    assert.deepEqual(c.reach([join(c.WEB, 'index.html')]).problems, ['reaches ../elsewhere/control/ui.js (web/index.html -> ../elsewhere/control/ui.js)']);
  });
});

test('self-test (a real tree): .hwc-web is a symlink to hwc/web; a relative import through it reaches the kit by its real path', () => {
  withTree({
    'repo/web/index.html': '<script type="module" src="./main.js"></script>',
    'repo/web/main.js': "import '../.hwc-web/ui/format.js';\n",
    'hwc/web/ui/format.js': '',
  }, (c) => {
    assert.deepEqual(c.reach([join(c.WEB, 'index.html')]).problems, ['reaches ../hwc/web/ui/format.js (web/index.html -> web/main.js -> ../hwc/web/ui/format.js)']);
  });
});

test('self-test (a real tree): a bare name through the importmap (hwc/ -> /hwc/) reaches the kit through the .hwc-web link', () => {
  withTree({
    'repo/web/index.html': `${IMPORTMAP}<script type="module">import 'hwc/ui/format.js';</script>`,
    'hwc/web/ui/format.js': '',
  }, (c) => {
    assert.deepEqual(c.reach([join(c.WEB, 'index.html')]).problems, ['reaches ../hwc/web/ui/format.js (web/index.html -> ../hwc/web/ui/format.js)']);
  });
});

test('self-test (a real tree): a root that is a symlink to a kit file is compared by its real path; roots are real paths', () => {
  withTree({
    'repo/web/index.html': '<script type="module"></script>',
    'repo/web/shared/keep.js': '',
    'hwc/web/ui/errors.js': '',
  }, (c, tmp) => {
    symlinkSync(join(tmp, 'hwc', 'web', 'ui', 'errors.js'), join(tmp, 'repo', 'web', 'shared', 'errs.js'));
    const { problems } = c.reach(c.roots());
    assert.ok(problems.includes('reaches ../hwc/web/ui/errors.js (../hwc/web/ui/errors.js)'), problems.join('\n'));
  });
});

test('self-test (a real tree): a sibling directory whose name starts with the root or hwc name is outside, not inside', () => {
  withTree({
    'repo/web/index.html': '<script type="module" src="./main.js"></script>',
    'repo/web/main.js': "import '../../repo-sib/x.js';\nimport '/hwc/../web-old/y.js';\n",
    'repo-sib/x.js': '',
  }, (c) => {
    assert.deepEqual(c.reach([join(c.WEB, 'index.html')]).problems, [
      'web/main.js imports "../../repo-sib/x.js": outside the repo and hwc',
      'web/main.js imports "/hwc/../web-old/y.js": outside the repo and hwc',
    ]);
  });
});

test('self-test (a real tree): a bare name the importmap does not map is named with its file; URL-mapped names are not followed', () => {
  withTree({
    'repo/web/index.html': '<script type="importmap">{ "imports": { "hwc/": "/hwc/", "three": "https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js", "vend/": "./vendor/" } }</script>\n'
      + '<script type="module">import "three"; import "vend/a.js"; import "nope"; import "hwc/ui/format.js";</script>',
    'repo/web/vendor/a.js': '',
    'hwc/web/ui/format.js': '',
  }, (c) => {
    const { seen, problems } = c.reach([join(c.WEB, 'index.html')]);
    assert.ok(seen.has(join(c.WEB, 'vendor', 'a.js')), 'the vend/ mapping is followed to its file');
    assert.deepEqual(problems, [
      'web/index.html imports "nope": the importmap of web/index.html does not map it',
      'reaches ../hwc/web/ui/format.js (web/index.html -> ../hwc/web/ui/format.js)',
    ]);
  });
});

test('self-test: mapSpec takes an exact key, else the longest trailing-slash prefix; a key without the slash is no prefix', () => {
  const m = { three: 'T', 'three/addons/': 'https://x/jsm/', 'three/': 'https://bad/', 'hwc/': '/hwc/' };
  assert.equal(mapSpec('three', m), 'T');
  assert.equal(mapSpec('three/addons/Orbit.js', m), 'https://x/jsm/Orbit.js');
  assert.equal(mapSpec('three/x.js', m), 'https://bad/x.js');
  assert.equal(mapSpec('hwc/ui/a.js', m), '/hwc/ui/a.js');
  assert.equal(mapSpec('threes', m), null, 'a key without a trailing slash is not a prefix');
  assert.equal(mapSpec('nope', m), null);
});

test('self-test: a dynamic import with a computed specifier fails, named with its file and the position of the import', () => {
  const src = "const a = 1;\nconst m = await import(`./pages/${name}.js`);\n";
  assert.throws(() => specs(src, 'web/x.js'), /^Error: web\/x\.js:2:17: a dynamic import with a computed specifier/);
  assert.throws(() => specs('import(name)', 'y.js'), /^Error: y\.js:1:1: a dynamic import/);
  assert.throws(() => specs("import('./a' + b)", 'z.js'), /^Error: z\.js:1:1: a dynamic import/);
  assert.throws(() => specs('const m = await import(/* @vite-ignore */ url);', 'v.js'), /v\.js:1:17: a dynamic import/, 'an in-file marker is no exemption');
  const files = { [join(WEB, 'index.html')]: '<script type="module" src="./m.js"></script>', [join(WEB, 'm.js')]: 'await import(p);\n' };
  assert.throws(() => C.reach([join(WEB, 'index.html')], (f) => files[f] ?? null), /m\.js:1:7: a dynamic import with a computed specifier/);
});

test('self-test: an allowed computed import is skipped by its exact expression; any other computed import in the file fails', () => {
  assert.deepEqual(specs('const m = await import(/* @vite-ignore */ url);', 'v.js', new Set(['url'])), []);
  assert.throws(() => specs('await import(/* @vite-ignore */ url);\nawait import(other);', 'v.js', new Set(['url'])), /^Error: v\.js:2:7: a dynamic import/);
  assert.throws(() => specs('await import(urls);', 'v.js', new Set(['url'])), /^Error: v\.js:1:7: a dynamic import/, 'a longer name is not the allowed one');
  assert.deepEqual(computedExprs('await import(/* @vite-ignore */ url);\nimport(a + b);'), ['url', 'a + b'], 'the argument text, comments removed');
});

test('self-test: the scan sees static, side-effect, export-from and literal dynamic imports, and nothing in comments or strings', () => {
  const sample = "import { a } from './a.js';\nimport './side.js';\nexport { b } from '../b/c.js';\n// import g from './commented.js';\nconst s = 'import h from \"./str.js\"';\nconst m = await import('./d.js');\nconst t = await import(`./e.js`);\n";
  assert.deepEqual(specs(sample), ['./a.js', './side.js', '../b/c.js', './d.js', './e.js']);
});

test('self-test (a real tree): parse5 reads a > inside a quoted attribute as data, and a commented-out script is not a script', () => {
  withTree({
    'repo/web/index.html': '<!-- <script type="module" src="./ghost.js"></script> -->\n<script type="module" data-x="a>//" src="./kit.js"></script>',
    'repo/web/kit.js': "import '../.hwc-web/ui/format.js';\n",
    'hwc/web/ui/format.js': '',
  }, (c) => {
    assert.deepEqual(c.reach([join(c.WEB, 'index.html')]).problems, ['reaches ../hwc/web/ui/format.js (web/index.html -> web/kit.js -> ../hwc/web/ui/format.js)']);
  });
});

test('self-test: a RUNTIME_URL entry needs a non-empty reason, a declared count that matches, a file, and an allowance that is named', () => {
  const simplify = 'hwc/shared/simplify.js';
  assert.ok(runtimeProblems(new Map([[simplify, new Map([['url', { count: 1, why: '' }]])]]), C).some((p) => p === `${simplify} "url": give the reason`));
  assert.ok(runtimeProblems(new Map([[simplify, new Map([['url', { count: 1, why: '  ' }]])]]), C).some((p) => p.endsWith('give the reason')), 'a blank reason is no reason');
  assert.ok(runtimeProblems(new Map([[simplify, new Map([['url', { count: 2, why: 'x' }]])]]), C).some((p) => p.includes('occurs 1 times, declared 2')));
  assert.ok(runtimeProblems(new Map([[simplify, new Map()]]), C).some((p) => p.includes('no allowed import')));
  assert.ok(runtimeProblems(new Map([['hwc/nope.js', new Map([['url', { count: 1, why: 'x' }]])]]), C).some((p) => p.endsWith('not a file')));
});

test('RUNTIME_URL: each file exists, each allowed expression has a reason and occurs exactly as many times as declared, and nothing else is allowed', () => {
  assert.deepEqual(runtimeProblems(RUNTIME_URL, C), []);
});

test('self-test: the honesty guard: a file with a computed import the declaration does not name fails even when the walk never reaches it', () => {
  assert.ok(runtimeProblems(new Map([['hwc/shared/simplify.js', new Map()]]), C).some((p) => /a dynamic import with a computed specifier/.test(p)));
});
