// #437: the geometry questions (web/shared/inspect.js `ask`: place, joint, report, inspect) go to the hub the tab's line is on
// (hubTarget.origin()), not the hub that served the page; the control page's startup hands that origin to `ask` (start.js).
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { parse } from 'acorn';
import { ask, askAt } from '../web/shared/inspect.js';

let url = new URL('http://h:8730/control.html');
globalThis.location = new Proxy({}, { get: (_, k) => url[k] });
globalThis.history = { state: null, replaceState(_s, _t, u) { url = new URL(String(u), url); } };
const { hubTarget } = await import('hwc/control/hubtarget.js');

const asked = [];
globalThis.fetch = (u, init) => { asked.push([String(u), init?.method ?? 'GET']); return Promise.resolve({ ok: true, json: () => Promise.resolve({ ok: true }) }); };
const take = () => asked.splice(0);

test('by default a question goes to the hub that served the page (a relative URL), a POST as JSON', async () => {
  await ask('inspect');
  await ask('place', { pose: 1 });
  assert.deepEqual(take(), [['./api/inspect', 'GET'], ['./api/place', 'POST']]);
});

test('once the page names its line\'s hub, every question follows it at the next ask, a switch back included', async () => {
  askAt(() => hubTarget.origin());
  await ask('place', { pose: 1 });
  hubTarget.set(8731); // an in-page switch to the sibling hub
  for (const what of ['place', 'joint', 'report']) await ask(what, {});
  await ask('inspect');
  hubTarget.set(8730); // and back to the page's own
  await ask('place', {});
  assert.deepEqual(take(), [['./api/place', 'POST'],
    ...['place', 'joint', 'report'].map((w) => [`http://h:8731/api/${w}`, 'POST']),
    ['http://h:8731/api/inspect', 'GET'], ['./api/place', 'POST']]);
  askAt(() => '');
});

test('start.js hands the line\'s origin to ask before the page asks anything (shared/ does not import control/)', () => {
  const text = readFileSync(`${process.env.HWC_WEB}/control/start.js`, 'utf8');
  const body = parse(text, { ecmaVersion: 'latest', sourceType: 'module' }).body;
  const main = readFileSync(new URL('../web/control/main.js', import.meta.url), 'utf8');
  assert.match(main, /import \{ askAt \} from '\.\.\/shared\/inspect\.js';/);
  assert.match(main, /start\(build, \{[^}]*\baskAt\b/, 'and this page hands it to start');
  const start = body.map((s) => s.declaration ?? s).find((s) => s.type === 'FunctionDeclaration' && s.id.name === 'start');
  const call = start.body.body.find((s) => s.type === 'ExpressionStatement' && s.expression.callee?.name === 'askAt')?.expression;
  assert.ok(call, 'start() calls askAt(...) as a statement of its own');
  const [f] = call.arguments;
  assert.equal(text.slice(f.start, f.end), '() => hubTarget.origin()');
  assert.ok(call.start < text.indexOf('await hubTarget.settle()') && call.start < text.indexOf('await boot('), 'before the page loads anything');
});
