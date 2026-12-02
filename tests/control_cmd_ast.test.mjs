// The command guard (Phase 1): no page module under web/control builds a host message by hand. A message is built from its verb row
// (proto/cmd.js, verbmsg.js) and sent through cmd.run. The AST walk (acorn) reads every form a message's `type` can take:
//   an object's `type` key (any value: a literal, a variable, the shorthand {type}, a computed ['type'], a spread beside it),
//   an assignment to a `.type` member (m.type = x, m['type'] = x, m.type += x),
//   a pair ['type', v] (Object.fromEntries, new Map), a key defined by name (Reflect.set, defineProperty),
//   a string that spells a JSON key (JSON.parse('{"type":…}')).
// Strings and comments that only name a type, reading `m.type`, and destructuring `{ type }` from a value are not messages.
// The one allowance is a dynamic `type:` (its value is an expression, not a literal) in the two modules that build messages from the
// verb row (ALLOW below), each with the reason it may. A literal type is never allowed.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { parse } from 'acorn';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));
const ALLOW = {
  'verbmsg.js': 'the one builder: msg = { type: row.type, ... } copies the verb row\'s own type (an expression, never a literal)',
  'proto/cmd.js': 'the one sender: it names the type of a refusal from the caller\'s argument, so a dynamic type key may appear here',
};

const keyName = (p) => {
  if (p.computed) return p.key.type === 'Literal' ? p.key.value : p.key.type === 'TemplateLiteral' && p.key.expressions.length === 0 ? p.key.quasis[0].value.cooked : null;
  return p.key.type === 'Identifier' ? p.key.name : p.key.value;
};
const isStr = (v) => (v.type === 'Literal' && typeof v.value === 'string') || (v.type === 'TemplateLiteral' && v.expressions.length === 0);
const strOf = (v) => (v.type === 'Literal' && typeof v.value === 'string' ? v.value : v.type === 'TemplateLiteral' && v.expressions.length === 0 ? v.quasis[0].value.cooked : null);
const JSON_TYPE_KEY = /["']type["']\s*:/; // a string spelling a quoted key: JSON text with a type key
const memberName = (m) => (m.computed ? strOf(m.property) : m.property.name);

/** The message-shaped forms of one module's source: [{ line, text, why }]. `file` is its path under web/control (the ALLOW key). */
export function rawMessages(src, file = '') {
  const hits = [];
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  const add = (node, why) => hits.push({ line: node.loc.start.line, text: src.slice(node.start, node.end).slice(0, 120), why });
  const blobOptions = new Set(); // new Blob([...], { type }): the MIME type of a file, not a message
  (function visit(node) {
    if (!node || typeof node.type !== 'string') return;
    if (node.type === 'NewExpression' && ['Blob', 'File'].includes(node.callee.name) && node.arguments[1]?.type === 'ObjectExpression') {
      blobOptions.add(node.arguments[1]);
    }
    if (node.type === 'ObjectExpression' && !blobOptions.has(node)) {
      for (const p of node.properties) {
        if (p.type !== 'Property' || keyName(p) !== 'type') continue;
        const dynamic = !p.shorthand && !isStr(p.value);
        if (ALLOW[file] && dynamic) continue;
        add(node, p.shorthand ? 'a shorthand type key' : 'a type key');
        break;
      }
    } else if (node.type === 'AssignmentExpression' && node.left.type === 'MemberExpression' && memberName(node.left) === 'type') {
      add(node, 'assigns a .type member');
    } else if (node.type === 'ArrayExpression' && node.elements.length === 2 && node.elements[0] && strOf(node.elements[0]) === 'type') {
      add(node, 'a [type, value] pair');
    } else if (node.type === 'CallExpression') {
      const name = node.callee.type === 'Identifier' ? node.callee.name : node.callee.type === 'MemberExpression' ? node.callee.property.name : '';
      if ((name === 'defineProperty' || name === 'set') && node.arguments[1] && strOf(node.arguments[1]) === 'type') add(node, 'defines a type key by name');
    } else if (node.type === 'Literal' && typeof node.value === 'string' && JSON_TYPE_KEY.test(node.value)) {
      add(node, 'JSON text with a type key');
    } else if (node.type === 'TemplateLiteral' && node.quasis.some((q) => JSON_TYPE_KEY.test(q.value.cooked ?? ''))) {
      add(node, 'JSON text with a type key');
    }
    for (const k of Object.keys(node)) {
      const v = node[k];
      if (Array.isArray(v)) v.forEach(visit);
      else if (v && typeof v.type === 'string') visit(v);
    }
  })(ast);
  return hits;
}

/**
 * The cmd.run calls of one module's source that pass no refusal handler (the 5th argument): [{ line, text }]. Without one, a value the
 * verb row refuses (a missing row, a bound) throws out of the handler, and the card shows nothing (proto/cmd.js).
 */
export function unhandledRuns(src) {
  const hits = [];
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  (function visit(node) {
    if (!node || typeof node.type !== 'string') return;
    if (node.type === 'CallExpression' && node.callee.type === 'MemberExpression' && node.callee.object.name === 'cmd'
      && node.callee.property.name === 'run' && node.arguments.length < 5) {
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

const wrap = (body) => `export const f = () => {\n${body}\n};`;
const hitsOf = (body, file = 'x.js') => rawMessages(wrap(body), file);

test('the scan finds each form a hand-made message can take (an empty scan would pass everything else)', () => {
  const forms = [
    "send({ type: 'x' })", "send({ 'type': 'x' })", 'send({ type: `x` })', "send({ ['type']: 'x' })", "send({ ...base, type: 'x' })",
    "send(Object.assign({}, { type: 'x' }))", "const m = { type: 'x', action: a };",
  ];
  for (const f of forms) assert.equal(hitsOf(f).length, 1, f);
});

test('the scan reads each evasion of the type key as a message (a red test per form)', () => {
  const evasions = [
    "m.type = 'x';", // an assignment to a .type member
    'm.type = T;', // a variable value on a member
    "m['type'] = x;", // a computed member assignment
    'm.type += x;', // a compound assignment
    'const o = { type };', // the shorthand
    'const o = { type: T };', // a variable value
    "const o = JSON.parse('{\"type\":\"x\"}');", // JSON text spelling the key
    'const o = JSON.parse(`{"type": ${x}}`);', // a template spelling it
    "const o = Object.fromEntries([['type', x], ['action', a]]);", // a pair
    "const o = new Map([['type', x]]);", // a pair in a Map
    "Reflect.set(m, 'type', x);", // a key set by name
    "Object.defineProperty(m, 'type', { value: x });", // a key defined by name
    "send({ ...base, type })", // a shorthand beside a spread
  ];
  for (const f of evasions) assert.ok(hitsOf(f).length >= 1, `not read: ${f}`);
});

test('a dynamic type key is allowed only in the two message modules (ALLOW), and a literal type never is', () => {
  assert.deepEqual(hitsOf('send({ type: row.type });', 'verbmsg.js'), []);
  assert.deepEqual(hitsOf('send({ type: row.type });', 'proto/cmd.js'), []);
  assert.equal(hitsOf('send({ type: row.type });', 'bench/legs.js').length, 1);
  assert.equal(hitsOf("send({ type: 'x' });", 'verbmsg.js').length, 1);
  assert.equal(hitsOf("send({ type: 'x' });", 'proto/cmd.js').length, 1);
  assert.equal(hitsOf('send({ type });', 'verbmsg.js').length, 1, 'the shorthand is a key the allowance does not cover');
});

test('the allowance has a reason of 40+ characters for each module, and each module exists', () => {
  for (const [file, reason] of Object.entries(ALLOW)) {
    assert.ok(reason.length >= 40, `${file}: a reason of 40+ characters`);
    assert.doesNotThrow(() => readFileSync(join(CONTROL, file)), file);
  }
});

test('the scan ignores what is not a message: a string or comment that names a type, reading a member, a destructuring', () => {
  const quiet = [
    "const s = \"{ type: 'x' }\";", "// send({ type: 'x' })", "send({ kind: 'x', name: 'type' })", 'if (m.type === x) a();',
    'const { type } = m;', "const t = m.type ?? 'x';", "const s = 'the type of the command';",
    'new Blob([text], { type })', "new Blob([text], { type: 'text/plain' })", // a file's MIME type, not a message
  ];
  for (const f of quiet) assert.deepEqual(hitsOf(f), [], f);
});

test('the refusal scan finds a cmd.run with no handler, and not one with it (the guard below is only as good as this)', () => {
  assert.equal(unhandledRuns("export const f = () => { cmd.run(send, 'x', null, {}); };").length, 1);
  assert.equal(unhandledRuns("export const f = () => { cmd.run(send, 'x', null, {}, (r) => r); };").length, 0);
  assert.equal(unhandledRuns("export const f = () => { cmd.run(send, 'x', null, {}, () => {}); };").length, 0, 'an explicit handler, even an empty one, is a choice');
});

test('every page command names its refusal handler: a build refusal (no row, a bound) is said on the card, never thrown out of a handler', () => {
  const hits = modules(CONTROL).flatMap((p) => unhandledRuns(readFileSync(p, 'utf8')).map((h) => `${relative(CONTROL, p)}:${h.line}: ${h.text}`));
  assert.deepEqual(hits, []);
});

test('no page module under web/control builds a host message by hand (every message is cmd.run / cmd.build of its verb row)', () => {
  const hits = modules(CONTROL).flatMap((p) => {
    const file = relative(CONTROL, p);
    return rawMessages(readFileSync(p, 'utf8'), file).map((h) => `${file}:${h.line}: ${h.why}: ${h.text}`);
  });
  assert.deepEqual(hits, []);
});
