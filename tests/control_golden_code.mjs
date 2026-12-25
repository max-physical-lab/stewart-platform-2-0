// Does page.js still make a call the golden table pins (control_golden_messages.test.mjs)? Read on acorn's AST: a call that can run, never
// one in a comment, a string or a dead branch (`if (false)`, `while (0)`, the code after a return). A call's text is the whole call,
// callback arguments included. A dead branch is one whose test is constant (a literal, `!` of one, a comparison of two literals), or code
// after a return/throw/break/continue in its block: a test the reader cannot fold counts as live.
import { readFileSync } from 'node:fs';
import { parse } from 'acorn';

const CONTROL = new URL('../web/control/', import.meta.url);
export const OPTS = { ecmaVersion: 'latest', sourceType: 'module', locations: true };

// the source with every comment blanked to spaces (line breaks kept). acorn's onComment reads `//` anywhere (`x;//y` too)
function codeOf(src) {
  const at = [];
  parse(src, { ...OPTS, onComment: (_block, _text, start, end) => at.push([start, end]) });
  let out = src;
  for (const [a, b] of at.reverse()) out = out.slice(0, a) + out.slice(a, b).replace(/[^\n]/g, ' ') + out.slice(b);
  return out;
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
function callsOf(src) {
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
