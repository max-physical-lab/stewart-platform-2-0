// The call sites of build() in web/control/main.js, read as text: build's top-level statements, each a unit (a named local function,
// the bus.add registrations, the returned object, or the rest: "build"), and each unit's calls in source order. Comments and string
// contents are removed first; `?.` is `.`; a template's ${…} stays (its calls are real). Used by control_window_api.test.mjs.
// No parser: the tokens are a call is an identifier chain followed by `(`; keywords and array methods are not calls.

const KEYWORDS = new Set(['if', 'for', 'while', 'switch', 'catch', 'return', 'typeof', 'void', 'await', 'do', 'else', 'in', 'of', 'function']);
// array and string methods on local values (no window): not reach, so not in the table
export const LOCAL_METHODS = new Set(['some', 'every', 'map', 'filter', 'forEach', 'includes', 'find', 'slice', 'join', 'push', 'concat', 'toFixed']);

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
  const start = lines.findIndex((l) => l.startsWith('function build('));
  const end = lines.findIndex((l, i) => i > start && l === '}');
  if (start < 0 || end < 0) throw new Error('main.js: function build( and its closing brace are not where the test expects them');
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

// a callee's resolution: its root name and the path after it
export const pathOf = (callee) => callee.split('.');
