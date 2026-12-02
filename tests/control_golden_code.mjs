// Code-only views of the page's sources, for the golden table's checks, on acorn's AST (the parser the kit guard uses). A needle is
// found in code, never in a comment; a pin is a call that can run: a call inside a dead branch (`if (false)`, `while (0)`, the code
// after a return) does not count, nor does a string that spells one. Comments are blanked with their line breaks kept, so a line
// number still means the same line; a call's text is the whole call, callback arguments included. Known limit: a key or a property
// name that a variable decides (`[k]: v`, `m[k] = v`) is not read: the scanner sees literal names and the folds of literals only.
// A dead branch is one whose test is constant (a literal, `!` of one, a comparison of two literals), or code after a return/throw/break/
// continue in its block: no reachability analysis beyond that (a test the scanner cannot fold counts as live).
import { readFileSync, readdirSync } from 'node:fs';
import { parse } from 'acorn';

export const CONTROL = new URL('../web/control/', import.meta.url);
export const OPTS = { ecmaVersion: 'latest', sourceType: 'module', locations: true };

// the source with every comment blanked to spaces (line breaks kept). acorn's onComment reads `//` anywhere (`x;//y` too)
export function codeOf(src) {
  const at = [];
  parse(src, { ...OPTS, onComment: (_block, _text, start, end) => at.push([start, end]) });
  let out = src;
  for (const [a, b] of at.reverse()) out = out.slice(0, a) + out.slice(a, b).replace(/[^\n]/g, ' ') + out.slice(b);
  return out;
}

export const codeFile = (rel) => codeOf(readFileSync(new URL(rel, CONTROL), 'utf8'));

// every .js file under web/control, as paths relative to it (sorted)
export const controlFiles = () => readdirSync(CONTROL, { recursive: true }).filter((f) => f.endsWith('.js')).sort();

// the code lines of a file that hold `needle`: 1-based numbers, and the text
export function hits(rel, needle) {
  return codeFile(rel).split('\n').map((text, i) => ({ n: i + 1, text })).filter((l) => l.text.includes(needle));
}

const norm = (s) => s.replace(/\s+/g, ' ').trim();
const ENDS = new Set(['ReturnStatement', 'ThrowStatement', 'BreakStatement', 'ContinueStatement']);
// a constant test's value: a literal, `!` of one, or a comparison of two (=== !== == != < <= > >=); undefined for anything a variable decides
const constOf = (n) => {
  if (!n) return undefined;
  if (n.type === 'Literal') return { v: n.value };
  if (n.type === 'UnaryExpression' && n.operator === '!') { const c = constOf(n.argument); return c && { v: !c.v }; }
  if (n.type === 'BinaryExpression') {
    const a = constOf(n.left), b = constOf(n.right);
    if (!a || !b) return undefined;
    const ops = { '===': (x, y) => x === y, '!==': (x, y) => x !== y, '==': (x, y) => x == y, '!=': (x, y) => x != y, '<': (x, y) => x < y, '<=': (x, y) => x <= y, '>': (x, y) => x > y, '>=': (x, y) => x >= y };
    return ops[n.operator] && { v: ops[n.operator](a.v, b.v) };
  }
  return undefined;
};
const falsy = (n) => { const c = constOf(n); return c !== undefined && !c.v; }; // false, 0, '', null, and what folds to one
const truthy = (n) => { const c = constOf(n); return c !== undefined && !!c.v; };

// the CallExpressions that can run, as normalized texts (a dead branch, or code after a return in its block, is skipped)
export function callsOf(src) {
  const code = codeOf(src), out = [];
  const seq = (list, dead) => { let d = dead; for (const s of list) { walk(s, d); if (ENDS.has(s.type)) d = true; } };
  function walk(n, dead) {
    if (!n || typeof n.type !== 'string') return;
    if (n.type === 'CallExpression' && !dead) out.push(norm(code.slice(n.start, n.end)));
    switch (n.type) {
      case 'Program': case 'BlockStatement': case 'StaticBlock': return seq(n.body, dead);
      case 'SwitchCase': return seq(n.consequent, dead);
      case 'IfStatement': walk(n.test, dead); walk(n.consequent, dead || falsy(n.test)); return walk(n.alternate, dead || truthy(n.test));
      case 'ConditionalExpression': walk(n.test, dead); walk(n.consequent, dead || falsy(n.test)); return walk(n.alternate, dead || truthy(n.test));
      case 'LogicalExpression': {
        walk(n.left, dead);
        const skip = (n.operator === '&&' && falsy(n.left)) || (n.operator === '||' && truthy(n.left)) || (n.operator === '??' && n.left.type === 'Literal' && n.left.value !== null);
        return walk(n.right, dead || skip);
      }
      case 'WhileStatement': walk(n.test, dead); return walk(n.body, dead || falsy(n.test));
      case 'ForStatement': walk(n.init, dead); walk(n.test, dead); walk(n.update, dead); return walk(n.body, dead || (n.test && falsy(n.test)));
      default:
        for (const k of Object.keys(n)) { const v = n[k]; if (Array.isArray(v)) v.forEach((x) => walk(x, dead)); else if (v && typeof v.type === 'string') walk(v, dead); }
    }
  }
  walk(parse(code, OPTS), false);
  return out;
}

// does the file have a call that can run whose text is `pin` (whitespace-normalized, the whole call)
export const callRuns = (rel, pin) => callsOf(readFileSync(new URL(rel, CONTROL), 'utf8')).includes(norm(pin));

// the lines of a file where a wire message is built or sent (1-based): see the sites script for the forms
const SENDERS = new Set(['send', 'sendVerb', 'out', 'act', 'sim', 'command', 'verbMsg']);
const calleeName = (c) => (c.type === 'Identifier' ? c.name : c.type === 'MemberExpression' && !c.computed && c.property.type === 'Identifier' ? c.property.name : null);
// a property's key as a word: 'type' for a plain, quoted or shorthand key, and for a computed key that folds to it; '?' when a variable decides
const keyWord = (p) => (p.computed ? fold(p.key) ?? '?' : p.key.type === 'Identifier' ? p.key.name : String(p.key.value));
const isTypeKey = (w) => w === 'type'; // a dynamic key ([k]: v) is data, not a type word (a known limit: the header says so)
// a key folded to its string when it is a literal or a + of literals ('ty' + 'pe'); undefined for anything a variable decides
const fold = (n) => {
  if (n.type === 'Literal' && (typeof n.value === 'string' || typeof n.value === 'number')) return String(n.value);
  if (n.type === 'TemplateLiteral' && n.expressions.length === 0) return n.quasis[0].value.cooked;
  if (n.type === 'BinaryExpression' && n.operator === '+') { const a = fold(n.left), b = fold(n.right); return a === undefined || b === undefined ? undefined : a + b; }
  return undefined;
};
const JSON_TYPE = /"type"\s*:/;
function hasLiteralType(n) {
  if (!n || typeof n.type !== 'string') return false;
  if (n.type === 'Literal' && n.value === 'type') return true;
  // JSON text that spells the key: JSON.parse('{"type":…}') builds a message too
  if (n.type === 'Literal' && typeof n.value === 'string' && JSON_TYPE.test(n.value)) return true;
  if (n.type === 'TemplateLiteral' && n.quasis.some((q) => JSON_TYPE.test(q.value.cooked))) return true;
  return Object.keys(n).some((k) => { const v = n[k]; return Array.isArray(v) ? v.some(hasLiteralType) : v && typeof v.type === 'string' && hasLiteralType(v); });
}
export function candidateLines(rel) {
  return candidateLinesOf(codeFile(rel));
}

// the lines of a comment-blanked source that build a message (the candidate set): a sender, a literal type key, a cmd.run
export function candidateLinesOf(code) {
  const lines = new Set();
  const visit = (n) => {
    if (!n || typeof n.type !== 'string') return;
    let hit = false;
    if (n.type === 'CallExpression') {
      const nm = calleeName(n.callee);
      const cmdRun = n.callee.type === 'MemberExpression' && n.callee.object.name === 'cmd' && nm === 'run';
      const pair = n.callee.type === 'MemberExpression' && n.callee.object.type === 'Identifier' ? `${n.callee.object.name}.${nm}` : null;
      hit = SENDERS.has(nm) || cmdRun || (['JSON.parse', 'Object.fromEntries', 'Object.assign'].includes(pair) && n.arguments.some(hasLiteralType));
    } else if (n.type === 'ObjectExpression') {
      hit = n.properties.some((p) => p.type === 'Property' && isTypeKey(keyWord(p)));
    } else if (n.type === 'AssignmentExpression' && n.left.type === 'MemberExpression') {
      const w = n.left.computed ? fold(n.left.property) : n.left.property.name; // a dynamic key of an assignment is not a type (its value is data)
      hit = w === 'type';
    }
    if (hit) lines.add(n.loc.start.line);
    for (const k of Object.keys(n)) { const v = n[k]; if (Array.isArray(v)) v.forEach(visit); else if (v && typeof v.type === 'string') visit(v); }
  };
  visit(parse(code, OPTS));
  return lines;
}
