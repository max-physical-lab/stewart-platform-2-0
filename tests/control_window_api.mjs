// The control page's build() (web/control/main.js), run as the page runs it. The text of build() is read from main.js and evaluated with
// main.js's own imports (the real modules, the real desk and library, real three.js), so the windows are the ones the page builds.
// The only change to that text is one line before its `return {`: a call that hands build's top-level names to the test (`expose`),
// so the test can read each window. Everything else the test needs (the 3D app, the rig, the link, the first hello) is in
// control_window_env.mjs. control_window_api.test.mjs checks the rest against main.js's text.
import { readFileSync } from 'node:fs';
import { FIRST, LINK, makeApp, RIG } from './control_window_env.mjs';
import { declaredNames } from './control_window_reach.mjs';

export const MAIN_URL = new URL('../web/control/main.js', import.meta.url);
export const MAIN = readFileSync(MAIN_URL, 'utf8');

// build()'s text with the module constant it reads (BOTH, main.js:64): from that line to build's closing brace
export function buildText(src = MAIN) {
  const lines = src.split('\n');
  const s = lines.findIndex((l) => l.startsWith('const BOTH ='));
  const e = lines.findIndex((l, i) => i > s && l === '}');
  if (s < 0 || e < 0) throw new Error('main.js: no const BOTH or build closing brace where the test expects them');
  return lines.slice(s, e + 1).join('\n');
}

// the names main.js imports: local binding -> the module's value. Forms: `{ a }`, `{ a as b }`, `def`, `def, { … }`, `* as ns`.
export async function importsOf(src = MAIN) {
  const out = {};
  for (const m of src.matchAll(/^import (.+?) from '([^']+)';$/gm)) {
    const url = m[2].startsWith('.') ? new URL(m[2], MAIN_URL).href : m[2];
    const mod = await import(url);
    for (const [local, value] of bindingsOf(m[1].trim(), mod)) out[local] = value;
  }
  return out;
}
function bindingsOf(bind, mod) {
  const out = [];
  let rest = bind;
  const named = /\{([^}]*)\}/.exec(rest);
  if (named) {
    rest = (rest.slice(0, named.index) + rest.slice(named.index + named[0].length)).replace(/,/g, ' ').trim();
    for (const part of named[1].split(',').map((x) => x.trim()).filter(Boolean)) {
      const b = /^(\w+)(?:\s+as\s+(\w+))?$/.exec(part);
      if (!b || !(b[1] in mod)) throw new Error(`main.js: import "${part}" is not a binding the module exports ("name" or "name as local")`);
      out.push([b[2] ?? b[1], mod[b[1]]]);
    }
  }
  const ns = /^\*\s+as\s+(\w+)$/.exec(rest);
  if (ns) out.push([ns[1], mod]);
  else if (rest) {
    if (!/^\w+$/.test(rest)) throw new Error(`main.js: import binding "${rest}" is not a default name`);
    out.push([rest, mod.default]);
  }
  return out;
}

// build()'s text, with the expose call before its `return {`
export function instrumented(src = MAIN) {
  const text = buildText(src);
  const at = text.search(/^ {2}return \{$/m);
  if (at < 0) throw new Error('main.js: build() has no top-level `return {` where the test can expose its names');
  return `${text.slice(0, at)}  __expose({ ${declaredNames(src).join(', ')} });\n${text.slice(at)}`;
}

// The page as build(app, link, first) leaves it: `api` is what build returns, `win` every top-level name of build (a window, a
// local function, a value), `app` the 3D app the page was given, `probe` the ball the gate's hello would build (the page's `ball`
// is null until a simulated plant says so; its members are read from this one).
export async function buildPage() {
  const imports = await importsOf();
  const names = Object.keys(imports);
  const win = {};
  const make = new Function(...names, '__expose', `${instrumented()}\nreturn build;`);
  const app = makeApp(RIG);
  const build = make(...names.map((n) => imports[n]), (o) => Object.assign(win, o));
  const api = build(app, LINK, FIRST);
  const probe = imports.makeBall(app.v, app.rig, 0);
  return { api, win, app, imports, probe };
}
