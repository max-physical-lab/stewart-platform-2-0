// No command of this machine's own modules (web/control) hides its refusal; the shared modules' refusal paths are tested in
// hw-console (tests/control_cmd_default.test.mjs).
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { parse } from 'acorn';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));

// Static: no cmd.run call hides its refusal. A fifth argument that is an empty function is the silent form this guard forbids.
function silentRuns(src) {
  const hits = [];
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  (function visit(node) {
    if (!node || typeof node.type !== 'string') return;
    if (node.type === 'CallExpression' && node.callee.type === 'MemberExpression' && node.callee.object.type === 'Identifier'
      && node.callee.object.name === 'cmd' && node.callee.property.name === 'run' && node.arguments.length >= 5) {
      const f = node.arguments[4];
      if ((f.type === 'ArrowFunctionExpression' || f.type === 'FunctionExpression') && f.body.type === 'BlockStatement' && f.body.body.length === 0) {
        hits.push(f.loc.start.line);
      }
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

test('no cmd.run under web/control hides a refusal with an empty function', () => {
  assert.deepEqual(modules(CONTROL).flatMap((p) => silentRuns(readFileSync(p, 'utf8')).map((l) => `${relative(CONTROL, p)}:${l}`)), []);
});
