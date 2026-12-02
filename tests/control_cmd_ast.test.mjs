// The command guard (Phase 1): no page module builds a host message by hand. A message is built from its verb row (proto/cmd.js,
// verbmsg.js) and sent through cmd.run, so an object literal with a `type` key whose value is a string literal is a violation anywhere
// under web/control. The AST walk (acorn, as tests/control_kit_scan.mjs) reads the forms a literal can take: `type: 'x'`, `'type': 'x'`,
// `type: \`x\``, `['type']: 'x'`, `{...base, type: 'x'}`, `Object.assign({}, {type: 'x'})`. Strings and comments are not code.
// No allow-list: the one exception would be a page's own protocol message, and the page has none (its messages are the verb rows').
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { parse } from 'acorn';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));

const keyName = (p) => {
  if (p.computed) return p.key.type === 'Literal' ? p.key.value : p.key.type === 'TemplateLiteral' && p.key.expressions.length === 0 ? p.key.quasis[0].value.cooked : null;
  return p.key.type === 'Identifier' ? p.key.name : p.key.value;
};
const isStr = (v) => (v.type === 'Literal' && typeof v.value === 'string') || (v.type === 'TemplateLiteral' && v.expressions.length === 0);

/** The raw message literals of one module's source: [{ line, text }] (text: the object literal, trimmed). */
export function rawMessages(src) {
  const hits = [];
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  (function visit(node) {
    if (!node || typeof node.type !== 'string') return;
    if (node.type === 'ObjectExpression' && node.properties.some((p) => p.type === 'Property' && keyName(p) === 'type' && isStr(p.value))) {
      hits.push({ line: node.loc.start.line, text: src.slice(node.start, node.end).slice(0, 120) });
    }
    for (const k of Object.keys(node)) {
      const v = node[k];
      if (Array.isArray(v)) v.forEach(visit);
      else if (v && typeof v.type === 'string') visit(v);
    }
  })(ast);
  return hits;
}

function modules(dir) {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? modules(p) : p.endsWith('.js') ? [p] : [];
  }).sort();
}

test('the scan finds each form a hand-made message can take (an empty scan would pass everything else)', () => {
  const forms = [
    "send({ type: 'x' })", "send({ 'type': 'x' })", 'send({ type: `x` })', "send({ ['type']: 'x' })", "send({ ...base, type: 'x' })",
    "send(Object.assign({}, { type: 'x' }))", "const m = { type: 'x', action: a };",
  ];
  for (const f of forms) assert.equal(rawMessages(`export const f = () => {\n${f}\n};`).length, 1, f);
});

test('the scan ignores what is not a message: a dynamic type, a string or a comment that names one, another key', () => {
  const quiet = ["send({ type: row.type })", "const s = \"{ type: 'x' }\";", "// send({ type: 'x' })", "send({ kind: 'x', name: 'type' })", "f({ type })"];
  for (const f of quiet) assert.deepEqual(rawMessages(`export const f = () => {\n${f}\n};`), [], f);
});

test('no page module under web/control builds a host message by hand (every message is cmd.run / cmd.build of its verb row)', () => {
  const hits = modules(CONTROL).flatMap((p) => rawMessages(readFileSync(p, 'utf8')).map((h) => `${relative(CONTROL, p)}:${h.line}: ${h.text}`));
  assert.deepEqual(hits, []);
});
