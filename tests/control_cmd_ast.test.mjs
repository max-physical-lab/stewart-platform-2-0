// The command guard (Phase 1): no page module under web/control builds a host message by hand. A message is built from its verb row
// (web/control/proto/cmd.js, verbmsg.js) and sent through cmd.run. The AST walk (acorn) reads every form a message's `type` can take:
//   an object's `type` key (any value: a literal, a variable, the shorthand {type}, a computed ['type'], a spread beside it),
//   an assignment to a `.type` member (m.type = x, m['type'] = x, m.type += x),
//   a pair ['type', v] (Object.fromEntries, new Map), a key defined by name (Reflect.set, defineProperty),
//   a string that spells a JSON key (JSON.parse('{"type"…}')), a string concatenation or template folded like the golden scan does
//   ('{"type"' + ':"x"}', `{"type": ${x}}`).
// A key that is not a literal may name `type` at run time, so the dynamic forms are read too: a computed object key ({[k]: x}), an
// assignment to a member by a non-literal key (m[k] = x), Reflect.set / defineProperty by a non-literal key, and a [key, value] pair
// with a non-literal key in Object.fromEntries or a Map. Each of those in web/control is either a message builder's own key (ALLOW below,
// each with its reason) or it is a list of a page's own state (an index, a window id), and it is not a message.
// Strings and comments that only name a type, reading `m.type`, and destructuring `{ type }` from a value are not messages.
// Out of scope BY DESIGN (round 5): the guard stops an ACCIDENTAL hand-written message, not an adversary, so these are documented, not chased:
//   import() of a data: URL; a member named by concatenation (window['ev' + 'al']); JSON text whose key is a placeholder inside a
//   template (JSON.parse(`{${k}:1}`)); Object.fromEntries(keys.map(...)) (the pairs come from a call, not a literal pair); a timer given
//   a variable that holds text (a syntax walk does not know its type); a per-file exact-text allowance (DYNAMIC_ALLOW matches a file's
//   text, not each site). THE GUARD COVERS THE WEBSOCKET COMMAND PATH: a message that reaches link.send through cmd.run or a row's builder.
//   The direct fetch('./api/...') calls (web/shared/inspect.js, web/shared/boot.js) are a separate HTTP path and are not read here.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { parse } from 'acorn';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));
// a dynamic `type:` is allowed only in the one builder: its value is an expression (the row's own type), never a literal
const TYPE_ALLOW = {
  'verbmsg.js': 'the one builder: msg = { type: row.type, ... } copies the verb row\'s own type (an expression, never a literal)',
};
// the legitimate dynamic keys, by file and the exact source of the member or key (a reason of 40+ characters each; a stale entry fails)
const REASON_MIN = 40; // a reason says why, in a sentence: shorter is refused (the allowances' check below)
const reasonOk = (r) => typeof r === 'string' && r.length >= REASON_MIN;
const DYNAMIC_ALLOW = {
  'gate/gate.js': {
    '[OFF]': 'a state constant as a key of the frozen STATE_WHY table: the reason a control says for each machine state, never a message',
    '[BOOTING]': 'a state constant as a key of the frozen STATE_WHY table: the reason a control says for each machine state, never a message',
    '[ENABLING]': 'a state constant as a key of the frozen STATE_WHY table: the reason a control says for each machine state, never a message',
    '[CLEARING]': 'a state constant as a key of the frozen STATE_WHY table: the reason a control says for each machine state, never a message',
    '[STOPPED_STATE]': 'a state constant as a key of the frozen STATE_WHY table: the reason a control says for each machine state, never a message',
    '[FAULT]': 'a state constant as a key of the frozen STATE_WHY table: the reason a control says for each machine state, never a message',
  },
  'lease.js': {
    '[WHO]': 'the one holder name the page knows (PLAIN): a frozen table of the words shown for a holder, never a message to the host',
  },
  'power/view.js': {
    '[BOOTING]': 'a state constant as a key of the frozen VIEW table: the text and tone the chip shows for each machine state, never a message',
    '[OFF]': 'a state constant as a key of the frozen VIEW table: the text and tone the chip shows for each machine state, never a message',
    '[ENABLING]': 'a state constant as a key of the frozen VIEW table: the text and tone the chip shows for each machine state, never a message',
    '[ON]': 'a state constant as a key of the frozen VIEW table: the text and tone the chip shows for each machine state, never a message',
    '[STOPPED_STATE]': 'a state constant as a key of the frozen VIEW table: the text and tone the chip shows for each machine state, never a message',
    '[CLEARING]': 'a state constant as a key of the frozen VIEW table: the text and tone the chip shows for each machine state, never a message',
    '[FAULT]': 'a state constant as a key of the frozen VIEW table: the text and tone the chip shows for each machine state, never a message',
  },
  'catch/pad.js': {
    'out[moved]': 'a local vector by axis index (0 or 1); the pitcher\'s geometry, never a message',
  },
  'catch/trail.js': { 'times[n]': 'the trail\'s ring buffer of sample times, a typed array by index; local state, never a message' },
  'chart/timeaxis.js': {
    'out[k]': 'a layout of numbers by label index (chart geometry, pixels); never a message',
    'out[out.length - 1]': 'the last label of the layout (chart geometry, pixels); never a message',
    'res[i]': 'the layout result by label index (chart geometry, pixels); never a message',
  },
  'ghost.js': {
    'mounts[b.i]': 'a three.js mesh by leg index in a local table; never a message',
    'links[b.i]': 'a three.js mesh list by leg index in a local table; never a message',
    '(links[b.i] ??= [])[b.k]': 'a three.js mesh by leg and body index in a local table; never a message',
  },
  'pose.js': {
    'owed[what]': 'the set of owed answers by name (onSettle, walls): local flags for the target, never a message',
    'pose[k]': 'a joint vector by joint name (the leg table\'s own names), a local array of numbers; never a message',
  },
  'verbmsg.js': {
    'msg[key]': 'the one builder: a declared arg of the row (the host\'s verb table declares no arg named type)',
    'msg[k]': 'the one builder: an open row\'s field; type and action are skipped above, so the row\'s type is not overwritten',
  },
  'win/saved.js': { 'next[w.id]': 'a window\'s layout by its id in a local table; never a message' },
  'win/geometry.js': { 'out[b.id]': 'a window\'s layout by its id in a local table; never a message' },
  'win/strip.js': { 'at[t.id]': 'a tab\'s position by its id in a local table; never a message' },
};

const keyName = (p) => {
  if (p.computed) return p.key.type === 'Literal' ? p.key.value : p.key.type === 'TemplateLiteral' && p.key.expressions.length === 0 ? p.key.quasis[0].value.cooked : null;
  return p.key.type === 'Identifier' ? p.key.name : p.key.value;
};
const isStr = (v) => (v.type === 'Literal' && typeof v.value === 'string') || (v.type === 'TemplateLiteral' && v.expressions.length === 0);
const isLit = (v) => (v.type === 'Literal' && (typeof v.value === 'string' || typeof v.value === 'number')) || (v.type === 'TemplateLiteral' && v.expressions.length === 0);
const strOf = (v) => (v.type === 'Literal' && typeof v.value === 'string' ? v.value : v.type === 'TemplateLiteral' && v.expressions.length === 0 ? v.quasis[0].value.cooked : null);
const JSON_TYPE_KEY = /["']type["']\s*[:\u0000]/; // a string spelling a quoted key (\u0000: a dynamic piece, which may be the colon)
// JSON text decodes its \\uXXXX escapes before a key is read: JSON.parse('{"\\u0074ype":1}') has the key type
const unescapeJson = (t) => t.replace(/\\u([0-9a-fA-F]{4})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
const CODE_NAMES = new Set(['eval', 'Function']); // code built from text: any reference to them, by any name or member
const TIMERS = new Set(['setTimeout', 'setInterval', 'setImmediate', 'execScript']); // a timer runs its text as code when given text
const memberName = (m) => (m.computed ? strOf(m.property) : m.property.name);
// the member targets a pattern or a for head writes: [m.type] = x, ({ a: m[k] } = y), for (m.type of xs), m.type++
const targetsOf = (pat) => (!pat ? [] : pat.type === 'MemberExpression' ? [pat]
  : pat.type === 'ArrayPattern' ? pat.elements.flatMap(targetsOf)
  : pat.type === 'ObjectPattern' ? pat.properties.flatMap((p) => targetsOf(p.type === 'RestElement' ? p.argument : p.value))
  : pat.type === 'RestElement' ? targetsOf(pat.argument)
  : pat.type === 'AssignmentPattern' ? targetsOf(pat.left) : []);
const PLACEHOLDER = '\u0000';
// the text a string-building chain spells, its dynamic pieces as a placeholder
const pieceText = (p) => (p.type === 'Literal' && typeof p.value === 'string' ? p.value
  : p.type === 'TemplateLiteral' ? p.quasis.map((q) => q.value.cooked ?? '').join(PLACEHOLDER) : PLACEHOLDER);
const spelled = (parts) => parts.map(pieceText).join('');
const plusLeaves = (n) => (n.type === 'BinaryExpression' && n.operator === '+' ? [...plusLeaves(n.left), ...plusLeaves(n.right)] : [n]);

/** The message-shaped forms of one module's source: [{ line, text, full, why }]. `text` is short (for a report), `full` the exact source. */
export function rawMessages(src, file = '') {
  const hits = [];
  const seen = new Set();
  const ast = parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  // full: the exact source a DYNAMIC_ALLOW entry names (the node's own, or the bracketed key of a computed property)
  const add = (node, why, full = src.slice(node.start, node.end)) => {
    const key = `${node.start}:${why}:${full}`; // (a swap writes two members of one node: each is its own hit)
    if (seen.has(key)) return;
    seen.add(key);
    hits.push({ line: node.loc.start.line, text: full.slice(0, 120), full, why });
  };
  const blobOptions = new Set(); // new Blob([...], { type }): the MIME type of a file, not a message
  const attrBags = new Set(); // el(tag, { type }): an element's attributes (an <input type>), not a message: the one DOM builder's second argument
  const inChain = new Set(); // the pieces of a string chain: the chain is read as one, not piece by piece
  const doneChain = new Set();
  (function visit(node) {
    if (!node || typeof node.type !== 'string') return;
    if (node.type === 'NewExpression' && ['Blob', 'File'].includes(node.callee.name) && node.arguments[1]?.type === 'ObjectExpression') {
      blobOptions.add(node.arguments[1]);
    }
    if (node.type === 'CallExpression' && node.callee.type === 'Identifier' && node.callee.name === 'el' && node.arguments[1]?.type === 'ObjectExpression') {
      attrBags.add(node.arguments[1]);
    }
    if (node.type === 'ObjectExpression' && !blobOptions.has(node) && !attrBags.has(node)) {
      for (const p of node.properties) {
        if (p.type !== 'Property') continue;
        if (p.computed && !isLit(p.key)) add(p, 'a computed key that is not a literal', `[${src.slice(p.key.start, p.key.end)}]`);
        if (keyName(p) !== 'type') continue;
        const dynamic = !p.shorthand && !isStr(p.value);
        if (TYPE_ALLOW[file] && dynamic) continue;
        add(node, p.shorthand ? 'a shorthand type key' : 'a type key');
        break;
      }
    } else if (node.type === 'PropertyDefinition') { // a class field: type = 'x' is a key of the instance, sent as a message by JSON
      if (keyName(node) === 'type') add(node, 'a class field named type');
      else if (node.computed && !isLit(node.key)) add(node, 'a computed key that is not a literal', `[${src.slice(node.key.start, node.key.end)}]`);
    } else if (['AssignmentExpression', 'ForOfStatement', 'ForInStatement', 'UpdateExpression'].includes(node.type)) {
      // a write to a member: by assignment, by destructuring, by a for head, or by ++ (memberWrite: the name type, or a key not literal)
      const pats = node.type === 'AssignmentExpression' || node.type.startsWith('For') ? node.left : node.argument;
      for (const m of targetsOf(pats)) {
        if (memberName(m) === 'type') add(node, 'assigns a .type member');
        else if (m.computed && !isLit(m.property)) add(node, 'assigns a member by a key that is not a literal', src.slice(m.start, m.end));
      }
    } else if (node.type === 'ArrayExpression' && node.elements.length === 2 && node.elements[0] && strOf(node.elements[0]) === 'type') {
      add(node, 'a [type, value] pair');
    } else if (node.type === 'CallExpression' || node.type === 'NewExpression') {
      const callee = node.callee;
      const name = callee.type === 'Identifier' ? callee.name : callee.type === 'MemberExpression' ? memberName(callee) : '';
      if ((name === 'defineProperty' || name === 'set') && node.arguments[1] && strOf(node.arguments[1]) === 'type') add(node, 'defines a type key by name');
      // a timer given text (its code is a string), and JSON.parse of text that is not a literal (a key may be a variable): forbidden
      if (TIMERS.has(name) && node.arguments[0] && (node.arguments[0].type === 'TemplateLiteral' || (node.arguments[0].type === 'Literal' && typeof node.arguments[0].value === 'string') || (node.arguments[0].type === 'BinaryExpression' && node.arguments[0].operator === '+'))) add(node, 'a timer given text (its code runs as a string)');
      if (node.type === 'CallExpression' && callee.type === 'MemberExpression' && callee.object.name === 'JSON' && memberName(callee) === 'parse'
        && !isStr(node.arguments[0] ?? { type: 'Identifier' })) add(node, 'JSON.parse of text that is not a literal (a key may be a variable)');
      const reflective = callee.type === 'MemberExpression' && ['Reflect', 'Object'].includes(callee.object.name) && ['set', 'defineProperty'].includes(callee.property.name);
      if (reflective && node.arguments[1] && !isLit(node.arguments[1])) add(node, 'defines a key by a name that is not a literal');
      if (name === 'fromEntries' || (node.type === 'NewExpression' && callee.name === 'Map')) {
        for (const a of node.arguments) for (const e of a.type === 'ArrayExpression' ? a.elements : []) {
          if (e?.type === 'ArrayExpression' && e.elements.length === 2 && e.elements[0] && !isLit(e.elements[0])) add(e, 'a [key, value] pair with a key that is not a literal');
        }
      }
    } else if (node.type === 'BinaryExpression' && node.operator === '+' && !doneChain.has(node)) {
      const leaves = plusLeaves(node);
      for (const l of leaves) inChain.add(l);
      // every '+' inside the chain is part of it: its pieces are read once, from the top
      (function mark(n) { if (n.type === 'BinaryExpression' && n.operator === '+') { doneChain.add(n); mark(n.left); mark(n.right); } })(node);
      if (JSON_TYPE_KEY.test(unescapeJson(spelled(leaves)))) add(node, 'JSON text with a type key (a string chain)');
    } else if (node.type === 'Identifier' && CODE_NAMES.has(node.name)) {
      add(node, 'code built from text (eval, Function): a reference to it can make a message as code');
    } else if (node.type === 'MemberExpression' && memberName(node) === 'constructor') { // a call, a new, a read: Function is reached through it
      add(node, 'a .constructor member: Function is reached through it (code from text)');
    } else if (node.type === 'MemberExpression' && CODE_NAMES.has(memberName(node))) {
      add(node, 'code built from text (eval, Function): a member that names it can make a message as code');
    } else if (node.type === 'Literal' && typeof node.value === 'string' && !inChain.has(node)) {
      if (JSON_TYPE_KEY.test(unescapeJson(node.value))) add(node, 'JSON text with a type key');
    } else if (node.type === 'TemplateLiteral' && !inChain.has(node)) {
      if (JSON_TYPE_KEY.test(unescapeJson(spelled([node])))) add(node, 'JSON text with a type key');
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
 * verb row refuses (a missing row, a bound) throws out of the handler, and the card shows nothing (web/control/proto/cmd.js).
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

// the page's hits, minus the allowed dynamic keys; `used` records which allowances matched a form (a stale one fails below)
const DYNAMIC = /a computed key that is not|a key that is not a literal|a key by a name that is not|a \[key, value\] pair with a key|JSON\.parse of text that is not a literal/;
function pageHits() {
  const out = [], used = new Set();
  for (const p of modules(CONTROL)) {
    const file = relative(CONTROL, p);
    for (const h of rawMessages(readFileSync(p, 'utf8'), file)) {
      if (DYNAMIC.test(h.why) && DYNAMIC_ALLOW[file]?.[h.full]) { used.add(`${file}|${h.full}`); continue; }
      out.push(`${file}:${h.line}: ${h.why}: ${h.text}`);
    }
  }
  return { out, used };
}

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

test('the scan reads each dynamic-key form: a computed key, a member set by a variable, Reflect.set, a pair with a variable key', () => {
  const forms = [
    'send({ [k]: x })', "send({ ['ty' + 'pe']: x })", 'send({ [`${k}`]: x })', 'm[k] = x;', 'm[k] += x;',
    'Reflect.set(m, k, x);', 'Object.defineProperty(m, k, { value: x });', 'const o = Object.fromEntries([[k, x]]);',
    'const o = new Map([[k, x]]);',
  ];
  for (const f of forms) assert.equal(hitsOf(f, 'x.js').length, 1, `not read: ${f}`);
});

test('a dynamic key that is a literal (a number index, a quoted name) is not a dynamic form', () => {
  const quiet = ['const a = [0, 1]; a[0] = x;', "m['name'] = x;", "send({ ['kind']: x, [2]: y });", 'const o = new Map([[1, x]]);', 'Reflect.set(m, "kind", x);'];
  for (const f of quiet) assert.deepEqual(hitsOf(f), [], f);
});

test('a string built from pieces is read as one: the golden scan folds a constant concatenation, and a dynamic piece is a placeholder', () => {
  const forms = [
    "const s = '{\"type\"' + ':\"x\"}';", // the spec's pair of pieces
    "const s = '{\"ty' + 'pe\":\"x\"}';", // the key split across pieces
    "const s = '{\"type\":' + x + '}';", // a variable value after the colon
    "const s = '{\"type\"' + x + ':\"v\"}';", // a variable between the key and the colon
  ];
  for (const f of forms) assert.ok(hitsOf(f).length >= 1, `not read: ${f}`);
  assert.deepEqual(hitsOf("const s = '{\"name\":' + x + '}';"), [], 'a string chain that spells no type key is not a message');
  assert.equal(hitsOf("const s = '{\"type\"' + ':\"x\"}';").length, 1, 'read once, from the chain, not again from its pieces');
});

test('a dynamic type key is allowed only in the one message builder (TYPE_ALLOW), and a literal type never is', () => {
  assert.deepEqual(hitsOf('send({ type: row.type });', 'verbmsg.js'), []);
  assert.equal(hitsOf('send({ type: row.type });', 'proto/cmd.js').length, 1, 'cmd.js builds no message: no allowance');
  assert.equal(hitsOf("send({ type: 'x' });", 'verbmsg.js').length, 1);
  assert.equal(hitsOf('send({ type });', 'verbmsg.js').length, 1, 'the shorthand is a key the allowance does not cover');
});

test('the allowances have reasons of 40+ characters, and each TYPE_ALLOW module exists', () => {
  assert.ok(!reasonOk('x'.repeat(39)) && reasonOk('x'.repeat(40)), 'the threshold is 40 characters'); // (literal: a mutated constant must fail here)
  for (const [file, reason] of Object.entries(TYPE_ALLOW)) {
    assert.ok(reasonOk(reason), `${file}: a reason of ${REASON_MIN}+ characters`);
    assert.doesNotThrow(() => readFileSync(join(CONTROL, file)), file);
  }
  for (const [file, byText] of Object.entries(DYNAMIC_ALLOW)) {
    assert.doesNotThrow(() => readFileSync(join(CONTROL, file)), file);
    for (const [text, reason] of Object.entries(byText)) assert.ok(reasonOk(reason), `${file} ${text}: a reason of ${REASON_MIN}+ characters`);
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
  const { out } = pageHits();
  assert.deepEqual(out, []);
});

test('each dynamic-key allowance is used by a real form, so a stale or mistyped entry cannot hide a new one', () => {
  const { used } = pageHits();
  for (const [file, byText] of Object.entries(DYNAMIC_ALLOW)) {
    for (const text of Object.keys(byText)) assert.ok(used.has(`${file}|${text}`), `${file}: "${text}" matches no form (stale)`);
  }
});

test('the scan reads the evasions a page could use to hand-make a message: a class field, a destructuring target, a JSON text with a variable key, code from text', () => {
  const evasions = [
    "class C { type = 'x'; }", // a class field: an instance's own key, sent as JSON
    "class C { static type = 'x'; }", // ...static or not
    "class C { [k] = x; }", // a computed field whose key is not a literal
    "[m.type] = ['x'];", // a destructuring write to a member
    "({ a: m.type } = y);", // ...in an object pattern
    "[m[k]] = [x];", // ...by a key that is not a literal
    "for (m.type of xs) { }", // a for head writing a member
    "m.type++;", // an update of a member
    "const s = JSON.parse('{\"' + k + '\":\"x\"}');", // a JSON text whose key is a variable
    "const s = JSON.parse(text);", // any JSON.parse of a non-literal text
    "const f = new Function('return {type:\"x\"}');", // a message built as code
    "const v = eval('({type: 1})');", // ...or by eval
  ];
  for (const f of evasions) assert.ok(hitsOf(f).length >= 1, `not read: ${f}`);
});

test('a literal JSON text, a folded JSON text that spells no key, and a destructuring that reads are not messages', () => {
  const quiet = ["const s = JSON.parse('{\"name\":\"x\"}');", 'const { type: t } = m;', '[a, b] = [m.type, m.kind];', 'for (const x of m.type) { }'];
  for (const f of quiet) assert.deepEqual(hitsOf(f), [], f);
});

test('the premise of the verbmsg allowance: the host verb table declares no arg named type or action (verb_rows.json and verbtable.py)', () => {
  const declared = [];
  for (const r of JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'))) declared.push(...Object.keys(r.args ?? {}));
  const table = ['verbtable.py', 'calrows.py'].map((f) => readFileSync(new URL(`../host/contract/${f}`, import.meta.url), 'utf8')).join('\n');
  for (const m of table.matchAll(/args\(\s*"([^"]*)"\s*\)/g)) {
    for (const tok of m[1].split(/\s+/).filter(Boolean)) declared.push(tok.split(':')[0].replace(/\?$/, '')); // name?:type[bounds]
  }
  assert.ok(declared.length > 40, `the scan read the declarations (${declared.length})`);
  assert.deepEqual(declared.filter((n) => n === 'type' || n === 'action'), []);
});

// The evasions a review found (round 5): a code reference by any name or member, a timer given text, and a JSON key spelled by \u escapes
test('the scan reads the code-from-text evasions: an eval or Function by alias, computed member, sequence or Reflect; a timer given text', () => {
  const evasions = [
    "window['eval']('send(1)');", // a computed member
    "(0, eval)('send(1)');", // a sequence callee
    "const E = eval; E('send(1)');", // an alias
    "const F = Function; new F('return 1');", // an alias constructed
    "Reflect.construct(Function, ['return 1']);", // passed to Reflect
    "globalThis.eval('send(1)');", // a member, non-computed
    "setTimeout('send(1)', 0);", // a timer given text
    "window.setInterval(`send(${x})`, 9);", // a template, through a member
    "setImmediate('send(1)');",
    "window['setTimeout']('send(1)', 0);", // a timer by a computed member
  ];
  for (const f of evasions) assert.ok(hitsOf(f).length >= 1, `not read: ${f}`);
});

test('a JSON key spelled by \\u escapes is a type key: the escapes decode before the key test', () => {
  assert.ok(hitsOf(String.raw`const o = JSON.parse('{"\\u0074ype":"x"}');`).length >= 1, 'a \\u-escaped key');
  assert.ok(hitsOf(String.raw`const s = '{"\\u0074ype"' + ':"x"}';`).length >= 1, 'a \\u-escaped key split across a string chain');
  assert.deepEqual(hitsOf(String.raw`const o = JSON.parse('{"\\u006eame":"x"}');`), [], 'a \\u-escaped key that is not type');
});

test('the three false-positive forms (a swap, a counter, JSON of storage) are dynamic-key forms: each allowance by its exact text', () => {
  const swap = hitsOf('[a[i], a[j]] = [a[j], a[i]];');
  assert.deepEqual(swap.map((h) => h.full).sort(), ['a[i]', 'a[j]'], 'the swap writes two members');
  const count = hitsOf('counts[k]++;');
  assert.deepEqual(count.map((h) => h.full), ['counts[k]']);
  const stored = hitsOf('const v = JSON.parse(localStorage.getItem(KEY));');
  assert.deepEqual(stored.map((h) => h.full), ['JSON.parse(localStorage.getItem(KEY))']);
  for (const h of [...swap, ...count, ...stored]) assert.ok(DYNAMIC.test(h.why), `${h.why} is a route DYNAMIC_ALLOW can take by its text`);
});

// Round 5 (review): Function reached through any .constructor (an arrow's, a class's), and a timer given a concatenated text
test('the scan reads Function reached through any .constructor: a call, a new, a read, a computed name', () => {
  const evasions = [
    "(()=>{}).constructor('return 1')();", // the arrow's constructor is Function
    "(function(){}).constructor('send(1)')();",
    "new (()=>{}).constructor('return 1');",
    "const F = (()=>{}).constructor; F('return 1');", // an alias read from the member
    "(()=>{})['constructor']('return 1')();", // a computed name
    "const C = x.constructor;", // any read of the member
  ];
  for (const f of evasions) assert.ok(hitsOf(f).length >= 1, `not read: ${f}`);
  assert.deepEqual(hitsOf('class C { constructor(a) { this.a = a; } }'), [], 'a class’s constructor method is not a member read');
});

test('a timer given a concatenated text is read: its code is a string built at run time', () => {
  assert.ok(hitsOf("setTimeout('send(' + y + ')', 0);").length >= 1, 'a string + variable');
  assert.ok(hitsOf("setInterval('x' + y, 9);").length >= 1, 'a variable + string');
  assert.ok(hitsOf('setTimeout(`send(${x})`, 0);').length >= 1, 'a template');
  assert.deepEqual(hitsOf('setTimeout(() => send(1), 0);'), [], 'a function given to a timer is not text');
});

test('an element\'s attributes are not a message: el(tag, { type }) (an <input type="range">) passes; a type key anywhere else is read', () => {
  const lookalikes = ["el('input', { type: 'range', min: 0, max: 1 });", "el('input', { type: kind, value: v });", "el('button', { type: 'button' });"];
  for (const f of lookalikes) assert.deepEqual(hitsOf(f, 'x.js'), [], `a DOM attribute is not a message: ${f}`);
  assert.equal(hitsOf("send({ type: 'range' });", 'x.js').length, 1, 'the same key in a send is a message');
  assert.equal(hitsOf("const m = { type: 'range', action: a };", 'x.js').length, 1, 'a message-shaped object is read even outside a send');
  assert.equal(hitsOf("const o = { type: T };", 'x.js').length, 1, 'a bare type key (the evasion list) stays read');
});
