// The page's readiness routing, tested on the functions the real pages call: readinessRouter (web/control/earlyready.js, start.js),
// adoptHello and newer (modebar.js, main.js), lockModes and the gate (gate/gate.js). Balance must unlock with no reload when the
// host's push came in the boot window, and a stale session's push must not replay. The wiring of the pages to these functions is
// pinned by reading their source (a page with side effects is not imported here), as tests/control_bus.test.mjs does.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { parse } from 'acorn';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { readinessRouter } from '../web/control/earlyready.js';
import { adoptHello, lockModes, newer } from '../web/control/modebar.js';
import { createGate } from '../web/control/gate/gate.js';
import { rowOf } from '../web/control/verbmsg.js';
import { OPTS } from './control_golden_code.mjs';

const OFF = 'the machine is off: Enable it first';
const helloOff = { readiness: { rev: 1, modes: { balance: { ok: false, missing: [{ code: 'power', why: OFF }] } } } };
const pushedOn = { rev: 2, modes: { balance: { ok: true, missing: [] } } };
const src = (rel) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), 'utf8');

// the page's panels as main.js drives them: its `ready` variable, set by hello (adoptHello) and by a push (newer)
function panels() {
  let ready = null;
  return {
    hello: (m) => { ready = adoptHello(m); },
    readiness: (r) => { ready = newer(ready, r); },
    lockOf: () => {
      let reason = null;
      const gate = createGate(() => ({ up: true, paused: false, off: false, lead: null, readiness: ready, row: rowOf }));
      lockModes({ lock: (fn) => { reason = fn; } }, gate.why);
      return reason('balance');
    },
  };
}

test('a push that comes in the boot window is applied once the panels exist: Balance unlocks with no reload', () => {
  const r = readinessRouter();
  const ui = panels();
  r.hello();
  r.push(pushedOn); // the power came on before the panels: kept
  ui.hello(helloOff);
  assert.equal(ui.lockOf(), OFF, 'hello alone is locked');
  r.built(ui);
  assert.equal(ui.lockOf(), null, 'the kept push unlocks it');
});

test('with the panels up a push goes straight to them', () => {
  const r = readinessRouter();
  const ui = panels();
  ui.hello(helloOff);
  r.built(ui);
  r.push(pushedOn);
  assert.equal(ui.lockOf(), null);
});

test('the newest of several boot-window pushes is the one applied; an older one never wins', () => {
  const r = readinessRouter();
  const ui = panels();
  r.hello();
  r.push({ rev: 3, modes: { balance: { ok: false, missing: [{ code: 'lease', why: 'lease' }] } } });
  r.push(pushedOn); // rev 2 after rev 3: older
  ui.hello(helloOff);
  r.built(ui);
  assert.equal(ui.lockOf(), 'lease');
});

test('a new session\'s hello drops the old session\'s kept push (a stale page never replays it)', () => {
  const r = readinessRouter();
  const ui = panels();
  r.hello();
  r.push(pushedOn); // session 1 pushed it, then the line dropped
  r.hello(); // session 2
  ui.hello(helloOff);
  r.built(ui);
  assert.equal(ui.lockOf(), OFF, 'the new hello alone decides');
});

test('after a reconnect a hello with a lower rev replaces the stale document (adoptHello; newer keeps the stale one)', () => {
  const stale = { rev: 9, modes: { balance: { ok: true, missing: [] } } };
  const ui = panels();
  ui.readiness(stale);
  assert.equal(ui.lockOf(), null);
  ui.hello(helloOff); // session 2 starts again at rev 1, power off
  assert.equal(ui.lockOf(), OFF);
  assert.equal(newer(stale, helloOff.readiness).rev, 9, 'the hazard: newer would keep rev 9, so the hello must adopt');
});

// ---- the page wiring, by AST (acorn, parsed with the golden table's OPTS). A pin is a DIRECT statement of the named function's body.
// Not counted: a comment, a string, a function never called, an `if (false)`, a statement after a return/throw/break/continue of the
// same block, a second makeLink (the wiring must be the one `link` declaration's). Accepted forms: a call written on the name
// (`readiness.hello()`, `readiness?.hello()`, `ui.hello(hello)`); the makeLink options as an object literal; onHello and onReadiness
// as functions. An alias (`const r = readiness; r.hello()`) is not followed: write the call on its name.
const RUNS_OUT = new Set(['ReturnStatement', 'ThrowStatement', 'BreakStatement', 'ContinueStatement']);
const parseText = (text) => parse(text, OPTS);
const fnNamed = (ast, name) => ast.body.find((n) => n.type === 'FunctionDeclaration' && n.id?.name === name)
  ?? ast.body.flatMap((n) => (n.type === 'ExportNamedDeclaration' && n.declaration ? [n.declaration] : []))
    .find((n) => n.type === 'FunctionDeclaration' && n.id?.name === name);
// the dotted callee text of a call (`readiness.hello`, `ui.hello`, `bus.add`), through an optional chain; null for anything else
const callee = (node) => {
  const call = node?.type === 'ChainExpression' ? node.expression : node;
  if (call?.type !== 'CallExpression') return null;
  const dotted = (c) => (c.type === 'Identifier' ? c.name : c.type === 'MemberExpression' && !c.computed ? dottedOf(c) : null);
  const dottedOf = (c) => { const o = dotted(c.object); return o && `${o}.${c.property.name}`; };
  return dotted(call.callee);
};
const stmtCall = (s) => (s?.type === 'ExpressionStatement' ? callee(s.expression) : null);
const propOf = (obj, key) => obj?.properties?.find((p) => p.type === 'Property' && (p.key.name ?? p.key.value) === key)?.value;
// the statements of a block that run: those before its first return, throw, break or continue
const direct = (block) => {
  const i = block.body.findIndex((s) => RUNS_OUT.has(s.type));
  return i < 0 ? block.body : block.body.slice(0, i);
};
// every call of `name` anywhere under node (a dead branch included: a second makeLink is a second wiring, whatever it is in)
function callsNamed(node, name, found = []) {
  if (node.type === 'CallExpression' && callee(node) === name) found.push(node);
  for (const v of Object.values(node)) {
    for (const c of Array.isArray(v) ? v : [v]) if (c && typeof c.type === 'string') callsNamed(c, name, found);
  }
  return found;
}

// the wiring facts of start.js's text
function startWiring(text) {
  const start = fnNamed(parseText(text), 'start');
  const body = start ? direct(start.body) : [];
  const makes = start ? callsNamed(start, 'makeLink') : [];
  const decl = body.find((s) => s.type === 'VariableDeclaration' && s.declarations.some((d) => d.id.name === 'link'));
  const init = decl?.declarations.find((d) => d.id.name === 'link').init;
  const opts = makes.length === 1 && init === makes[0] ? init.arguments[0] : null; // the one makeLink, and it is `link`'s
  const onHello = propOf(opts, 'onHello');
  const onReadiness = propOf(opts, 'onReadiness');
  const helloRuns = onHello?.type === 'ArrowFunctionExpression' && onHello.body.type === 'BlockStatement' ? direct(onHello.body) : [];
  const i = body.findIndex((s) => stmtCall(s) === 'ui.hello');
  return {
    hello: helloRuns.some((s) => stmtCall(s) === 'readiness.hello'),
    push: onReadiness?.type === 'ArrowFunctionExpression' && callee(onReadiness.body) === 'readiness.push',
    built: i >= 0 && stmtCall(body[i + 1]) === 'readiness.built',
  };
}
// the modes hello of main.js's build(): the adoption is a direct, running statement of the handler
function mainWiring(text) {
  const build = fnNamed(parseText(text), 'build');
  const add = build && direct(build.body).find((s) => stmtCall(s) === 'bus.add' && s.expression.arguments[0]?.value === 'modes');
  const handler = propOf(add?.expression.arguments[1], 'hello')?.elements?.[1];
  return handler?.type === 'ArrowFunctionExpression' && handler.body.type === 'BlockStatement' && direct(handler.body).some((s) => (
    s.type === 'ExpressionStatement' && s.expression.type === 'AssignmentExpression' && s.expression.left.name === 'ready'
    && callee(s.expression.right) === 'adoptHello'));
}

test('wiring (start.js): onHello calls readiness.hello(), onReadiness pushes, readiness.built(ui) follows ui.hello(hello)', () => {
  const w = startWiring(src('../web/control/start.js'));
  assert.deepEqual(w, { hello: true, push: true, built: true });
});

test('wiring (main.js): the modes hello adopts the document (adoptHello), as a running statement of its handler', () => {
  assert.ok(mainWiring(src('../web/control/main.js')));
  assert.doesNotMatch(src('../web/control/main.js'), /ready = newer\(ready, m\.readiness\)/, 'a hello is never merged with newer');
});

// the traps: each reads as a wiring to a text search and is not one. Every one must come back with a missing wiring from the AST check.
const TRAPS = {
  'commented out': "export async function start(build) { const link = makeLink({ onHello: (h) => { // readiness.hello();\n }, onReadiness: (r) => readiness.push(r) }); ui.hello(hello); /* readiness.built(ui); */ }",
  'in an if (false)': "export async function start(build) { const link = makeLink({ onHello: (h) => { if (false) { readiness.hello(); } }, onReadiness: (r) => readiness.push(r) }); ui.hello(hello); if (false) { readiness.built(ui); } }",
  'in an unused function': "function unused() { readiness.hello(); readiness.built(ui); } export async function start(build) { const link = makeLink({ onHello: (h) => {}, onReadiness: (r) => {} }); ui.hello(hello); }",
  'in a string': "export async function start(build) { const link = makeLink({ onHello: (h) => { const s = 'readiness.hello();'; }, onReadiness: (r) => { const q = 'readiness.push(r)'; } }); const t = 'ui.hello(hello); readiness.built(ui);'; }",
  'in a template copy': "export async function start(build) { const link = makeLink({ onHello: (h) => {}, onReadiness: (r) => {} }); const t = `ui.hello(hello);\nreadiness.built(ui);`; }",
  'in an unused object': "const unusedObj = { onHello: (h) => { readiness.hello(); }, onReadiness: (r) => readiness.push(r) }; export async function start(build) { const link = makeLink({ onHello: (h) => {}, onReadiness: (r) => {} }); ui.hello(hello); }",
  'lazy span to an unused function': "export async function start(build) { const link = makeLink({ onHello: (h) => { function f() { readiness.hello(); } }, onReadiness: (r) => {} }); ui.hello(hello); }",
  'after a return in the same block': "export async function start(build) { const link = makeLink({ onHello: (h) => { return; readiness.hello(); }, onReadiness: (r) => readiness.push(r) }); ui.hello(hello); readiness.built(ui); }",
};
for (const [name, text] of Object.entries(TRAPS)) {
  test(`the pins reject a trap: ${name}`, () => {
    const w = startWiring(text);
    assert.ok(!w.hello || !w.push || !w.built, `the trap reads as a full wiring: ${JSON.stringify(w)}`);
  });
}
test('a second makeLink (a dummy first, the real one unwired) is no wiring at all', () => {
  const text = "export async function start(build) { const dummy = makeLink({ onHello: (h) => { readiness.hello(); }, onReadiness: (r) => readiness.push(r) }); const link = makeLink({ onHello: (h) => {}, onReadiness: (r) => {} }); ui.hello(hello); readiness.built(ui); }";
  assert.deepEqual(startWiring(text), { hello: false, push: false, built: true });
});
