// The control page's build() (web/control/main.js), run as the page runs it. The text of build() is read from main.js and evaluated with
// main.js's own imports (the real modules, the real desk and library, real three.js), so the windows are the ones the page builds.
// The only change to that text is one line before its `return {`: a call that hands build's top-level names to the test (`expose`),
// so the test can read each window. Everything else the test needs (the 3D app, the rig, the link, the first hello) is in
// control_window_env.mjs. control_window_api.test.mjs checks the rest against main.js's text.
import { readFileSync } from 'node:fs';
import { FIRST, LINK, makeApp, RIG } from './control_window_env.mjs';
import { buildLines, statementsOf } from './control_window_reach.mjs';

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

// the names main.js imports: binding -> the module's value (default or named)
export async function importsOf(src = MAIN) {
  const out = {};
  for (const m of src.matchAll(/^import (.+?) from '([^']+)';$/gm)) {
    const url = m[2].startsWith('.') ? new URL(m[2], MAIN_URL).href : m[2];
    const mod = await import(url);
    const bind = m[1].trim();
    if (bind.startsWith('{')) for (const n of bind.slice(1, -1).split(',').map((x) => x.trim()).filter(Boolean)) out[n] = mod[n];
    else out[bind] = mod.default;
  }
  return out;
}

// the names build() declares at its top level (const, let, function), in order: a destructuring's names, each declarator's name
export function declaredNames(src = MAIN) {
  const names = [];
  for (const stmt of statementsOf(buildLines(src))) {
    const fn = /^ {2}function (\w+)\(/.exec(stmt);
    if (fn) { names.push(fn[1]); continue; }
    const decl = /^ {2}(?:const|let) ([\s\S]*)$/.exec(stmt);
    if (!decl) continue;
    for (const part of splitTop(decl[1].replace(/;\s*$/, ''))) {
      const destructure = /^\{([^}]*)\}\s*=/.exec(part);
      if (destructure) { for (const n of destructure[1].split(',')) { const id = n.trim(); if (id) names.push(id); } continue; }
      const one = /^\s*([A-Za-z_$][\w$]*)\s*=/.exec(part);
      if (one) names.push(one[1]);
    }
  }
  return names;
}

// split on commas at bracket depth 0 (a declarator's initialiser may hold commas inside calls and objects)
function splitTop(s) {
  const out = []; let depth = 0, cur = '';
  for (const ch of s) {
    if ('([{'.includes(ch)) depth++;
    if (')]}'.includes(ch)) depth--;
    if (ch === ',' && depth === 0) { out.push(cur); cur = ''; } else cur += ch;
  }
  out.push(cur);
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
