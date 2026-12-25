// The control page's build() (web/control/page.js), run as the page runs it. The text of build() is read from web/control/page.js and evaluated with
// web/control/page.js's own imports (the real modules, the real desk and library, real three), so the windows are the ones the page builds.
// The only change to that text is one line before its `return {`: a call that hands build's top-level names to the test (`expose`),
// so the test can read each window. Everything else the test needs (the 3D app, the rig, the link, the first hello) is in
// control_window_env.mjs.
import { readFileSync } from 'node:fs';
import * as acorn from 'acorn';
import { FIRST, LINK, makeApp, RIG } from './control_window_env.mjs';

export const MAIN_URL = new URL('../web/control/page.js', import.meta.url);
const MAIN = readFileSync(MAIN_URL, 'utf8');

// build()'s text, from its declaration to its closing brace (the module's top level is the page's imports and build only)
export function buildText(src = MAIN) {
  const lines = src.split('\n');
  const s = lines.findIndex((l) => l.startsWith('export function build('));
  const e = lines.findIndex((l, i) => i > s && l === '}');
  if (s < 0 || e < 0) throw new Error('page.js: no export function build or its closing brace where the test expects them');
  return lines.slice(s, e + 1).join('\n').replace(/^export /m, ''); // the module's export is not part of the body
}

// the names web/control/page.js imports: local binding -> the module's value. Read with acorn (any layout: multi-line, trailing comments).
export async function importsOf(src = MAIN) {
  const out = {};
  for (const node of acorn.parse(src, { ecmaVersion: 'latest', sourceType: 'module' }).body) {
    if (node.type !== 'ImportDeclaration') continue;
    const from = node.source.value;
    const mod = await import(from.startsWith('.') ? new URL(from, MAIN_URL).href : from);
    for (const s of node.specifiers) {
      if (s.type === 'ImportNamespaceSpecifier') out[s.local.name] = mod;
      else if (s.type === 'ImportDefaultSpecifier') out[s.local.name] = mod.default;
      else {
        const name = s.imported.name ?? s.imported.value;
        if (!(name in mod)) throw new Error(`page.js: import "${name}" is not a binding the module exports`);
        out[s.local.name] = mod[name];
      }
    }
  }
  return out;
}

// the names build() declares at its own level: its functions, its const/let, a destructuring's locals
const boundBy = (p) => (p.type === 'ObjectPattern' ? p.properties.flatMap((x) => boundBy(x.value)) : [p.name]);
function declaredNames(src) {
  const build = acorn.parse(src, { ecmaVersion: 'latest', sourceType: 'module' }).body.find((n) => n.declaration?.id?.name === 'build').declaration;
  return build.body.body.flatMap((s) => (s.type === 'FunctionDeclaration' ? [s.id.name]
    : s.type === 'VariableDeclaration' ? s.declarations.flatMap((d) => boundBy(d.id)) : []));
}

// build()'s text, with the expose call before its `return {`
export function instrumented(src = MAIN) {
  const text = buildText(src);
  const at = text.search(/^ {2}return \{$/m);
  if (at < 0) throw new Error('page.js: build() has no top-level `return {` where the test can expose its names');
  return `${text.slice(0, at)}  __expose({ ${declaredNames(src).join(', ')} });\n${text.slice(at)}`;
}

// The page as build(app, link, first) leaves it: `api` is what build returns, `win` every top-level name of build (a window, a
// local function, a value).
export async function buildPage(first = FIRST) {
  const imports = await importsOf();
  const names = Object.keys(imports);
  const win = {};
  const make = new Function(...names, '__expose', `${instrumented()}\nreturn build;`);
  const build = make(...names.map((n) => imports[n]), (o) => Object.assign(win, o));
  const api = build(makeApp(RIG), LINK, first);
  return { api, win };
}
