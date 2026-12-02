// The call sites of build() in web/control/page.js, read as text: build's top-level statements, each a unit (a named local function,
// the bus.add registrations, the returned object, or the rest: "build"), and each unit's calls in source order. Comments and string
// contents are removed first; `?.` is `.`; a template's ${…} stays (its calls are real). Used by control_window_api.test.mjs.
// No parser: the tokens are a call is an identifier chain followed by `(`; keywords are not calls.
// KNOWN LIMITS (not pinned here): a call's arguments (only its callee name is); property reads that are not calls (`lead.sent` as a
// value); a callee reached through an alias (`const t = win.fn; t()`); a call inside a helper defined in another module.

const KEYWORDS = new Set(['if', 'for', 'while', 'switch', 'catch', 'return', 'typeof', 'void', 'await', 'do', 'else', 'in', 'of', 'function']);

// the text with comments and string contents removed: a call inside a template's ${…} is kept
export function cleanSource(text) {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\/\/[^\n]*/g, '')
    .replace(/`([^`]*)`/g, (_, inner) => `;${[...inner.matchAll(/\$\{([^}]*)\}/g)].map((m) => m[1]).join(';')};`)
    .replace(/'(?:[^'\\\n]|\\.)*'/g, "''")
    .replace(/"(?:[^"\\\n]|\\.)*"/g, '""')
    .replace(/\?\./g, '.')
    .replace(/\bfunction\s+\w+\s*\(/g, '(')          // a declaration's own name is not a call
    .replace(/^(\s*)\w+\([^)]*\)\s*\{/gm, '$1{');   // an object's method definition (return { error(e) { … } })
}

// the calls in a text, in order: dotted callee names (`pose.lock`, `has`, `lock`)
export function callsIn(text) {
  const out = [];
  for (const m of cleanSource(text).matchAll(/(?<![\w$.])([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*\(/g)) {
    if (!KEYWORDS.has(m[1])) out.push(m[1]);
  }
  return out;
}

// build()'s inner lines: from `function build(` to the line that closes it (a line of one brace at column 0)
export function buildLines(src) {
  const lines = src.split('\n');
  const start = lines.findIndex((l) => l.startsWith('function build(') || l.startsWith('export function build('));
  const end = lines.findIndex((l, i) => i > start && l === '}');
  if (start < 0 || end < 0) throw new Error('page.js: function build( and its closing brace are not where the test expects them');
  return lines.slice(start + 1, end);
}

// build's top-level statements: a line at two-space indent starts one (unless it closes a block: `  }` `  });` `  ]`)
export function statementsOf(lines) {
  const out = [];
  for (const line of lines) {
    if (/^ {2}[^\s})\]]/.test(line) || out.length === 0) out.push([line]);
    else out[out.length - 1].push(line);
  }
  return out.map((ls) => ls.join('\n'));
}

// which unit a top-level statement is: a named function, a bus registration, the returned object, or the rest (build)
export function unitOf(stmt) {
  const fn = /^ {2}(?:const|let|function) (\w+)\s*(?:=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>|\()/.exec(stmt);
  if (fn) return fn[1];
  const bus = /^ {2}bus\.add\('([\w-]+)'/.exec(stmt);
  if (bus) return `bus:${bus[1]}`;
  if (/^ {2}return \{/.test(stmt)) return 'return';
  return 'build';
}

// a bus registration's stages, in the order written (hello, frame), and each stage's calls
export function busStages(stmt) {
  const keys = [...stmt.matchAll(/\b(hello|frame):\s*\[/g)];
  const stages = {};
  keys.forEach((k, i) => {
    const end = i + 1 < keys.length ? keys[i + 1].index : stmt.length;
    stages[k[1]] = callsIn(stmt.slice(k.index, end));
  });
  return { order: keys.map((k) => k[1]), stages };
}

// every unit of build(): name -> { calls } (a bus registration: { stages: { order, calls } }), in source order (occurrences of a
// bus registration name get "#n")
export function unitsOf(src) {
  const units = new Map();
  const seen = new Map();
  for (const stmt of statementsOf(buildLines(src))) {
    let name = unitOf(stmt);
    if (name === 'build' && units.has('build')) { units.get('build').calls.push(...callsIn(stmt)); continue; }
    if (name === 'build') { units.set('build', { calls: callsIn(stmt) }); continue; }
    const n = (seen.get(name) ?? 0) + 1;
    seen.set(name, n);
    if (name.startsWith('bus:') && n > 1) name = `${name}#${n}`;
    if (name.startsWith('bus:')) {
      const b = busStages(stmt);
      units.set(name, { stages: b.order, calls: Object.fromEntries(b.order.map((s) => [s, b.stages[s]])) });
    } else {
      units.set(name, { calls: callsIn(stmt) });
    }
  }
  return units;
}

// the names build() declares at its own level (not inside a callback): every const/let declarator of every top-level statement
// (`lib = f(); const pal = g()` and `let a = 1, b = 2` both count), a destructuring's local names (a rename's local, no default),
// and each named function. Returned in source order.
export function declaredNames(src) {
  const names = [];
  for (const stmt of statementsOf(buildLines(src))) {
    const fn = /^ {2}function (\w+)\(/.exec(stmt);
    if (fn) names.push(fn[1]);
    else names.push(...declsIn(stmt));
  }
  return names;
}

// the const/let names a statement declares at depth 0 (its own level, not in a call's or a block's text)
export function declsIn(stmt) {
  const code = cleanSource(stmt);
  const names = [];
  let depth = 0;
  for (let i = 0; i < code.length; i++) {
    const ch = code[i];
    if ('([{'.includes(ch)) { depth++; continue; }
    if (')]}'.includes(ch)) { depth--; continue; }
    if (depth !== 0 || /[\w$.]/.test(code[i - 1] ?? '')) continue;
    const kw = /(?:const|let)\s+/y;
    kw.lastIndex = i;
    if (kw.test(code)) i = declaratorsFrom(code, kw.lastIndex, names) - 1;
  }
  return names;
}

// one declaration's declarators from index p: each name (identifier or destructuring), then its initialiser up to the next depth-0
// comma (another declarator) or the end (`;`, a newline at depth 0, an unmatched close). Returns the index it stopped at.
function declaratorsFrom(code, p, names) {
  let i = p;
  for (;;) {
    const id = /^[A-Za-z_$][\w$]*/.exec(code.slice(i));
    if (id) { names.push(id[0]); i += id[0].length; }
    else if (code[i] === '{' || code[i] === '[') {
      const close = closeOf(code, i);
      for (const part of splitTop(code.slice(i + 1, close))) {
        const local = part.replace(/=[\s\S]*$/, '').replace(/^\s*\.\.\./, '').split(':').pop().trim();
        if (/^[A-Za-z_$][\w$]*$/.test(local)) names.push(local);
      }
      i = close + 1;
    } else return i;
    let depth = 0;
    while (i < code.length) {
      const ch = code[i];
      if ('([{'.includes(ch)) depth++;
      else if (')]}'.includes(ch)) { if (depth === 0) return i; depth--; }
      else if (depth === 0 && (ch === ';' || ch === '\n')) return i;
      else if (depth === 0 && ch === ',') break;
      i++;
    }
    if (code[i] !== ',') return i;
    i += 1;
    while (code[i] === ' ') i += 1;
  }
}

// the index of the bracket that closes the one at i (any bracket kind counts toward the depth)
function closeOf(code, i) {
  let depth = 0;
  for (let j = i; j < code.length; j++) {
    if ('([{'.includes(code[j])) depth++;
    else if (')]}'.includes(code[j]) && --depth === 0) return j;
  }
  throw new Error(`page.js: unclosed bracket at "${code.slice(i, i + 40)}"`);
}

// split on commas at bracket depth 0 (a declarator's initialiser may hold commas inside calls and objects)
export function splitTop(s) {
  const out = []; let depth = 0, cur = '';
  for (const ch of s) {
    if ('([{'.includes(ch)) depth++;
    if (')]}'.includes(ch)) depth--;
    if (ch === ',' && depth === 0) { out.push(cur); cur = ''; } else cur += ch;
  }
  out.push(cur);
  return out;
}

// a callee's resolution: its root name and the path after it
export const pathOf = (callee) => callee.split('.');
