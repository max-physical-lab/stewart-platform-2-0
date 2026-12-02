// The page's entry (M6 survivor): web/control/main.js must call the page's start with the real build (web/control/page.js), and start.js must hand the
// hello to that build and tell the page the hello. The live page itself is built by control_window_api's real build() (buildPage).
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { parse } from 'acorn';
import { buildPage } from './control_window_api.mjs';

const src = (rel) => readFileSync(new URL(`../web/control/${rel}`, import.meta.url), 'utf8');
const ast = (rel) => parse(src(rel), { ecmaVersion: 'latest', sourceType: 'module' });

test('the entry (main.js) imports build from page.js and calls start(build) at top level, with a catch that fails the page', () => {
  const body = ast('main.js').body;
  const imported = (name, from) => body.some((s) => s.type === 'ImportDeclaration' && s.source.value === from
    && s.specifiers.some((sp) => sp.local.name === name));
  assert.ok(imported('build', './page.js'), 'main.js imports build from ./page.js');
  assert.ok(imported('start', './start.js'), 'main.js imports start from ./start.js');
  const calls = body.filter((s) => s.type === 'ExpressionStatement').map((s) => s.expression);
  const isStartBuild = (e) => e.type === 'CallExpression' && e.callee.type === 'Identifier' && e.callee.name === 'start'
    && e.arguments.length === 1 && e.arguments[0].type === 'Identifier' && e.arguments[0].name === 'build';
  const top = calls.find((e) => isStartBuild(e) || (e.type === 'CallExpression' && e.callee.type === 'MemberExpression'
    && e.callee.property.name === 'catch' && isStartBuild(e.callee.object)));
  assert.ok(top, 'main.js calls start(build) at top level (the page never starts without it)');
  assert.ok(calls.some((e) => e.type === 'CallExpression' && e.callee.type === 'MemberExpression' && e.callee.property.name === 'catch'),
    'start(build) has a catch: a failed boot is shown by fail(), not swallowed');
});

test('start.js builds the page on the hello and tells it the hello: build(app, link, hello) then ui.hello(hello), in that order', () => {
  const text = src('start.js');
  const at = text.indexOf('ui = build(app, link, hello);');
  assert.ok(at > 0, 'start.js builds the page with the host\'s hello');
  assert.ok(text.indexOf('ui.hello(hello);', at) > at, 'the hello reaches the page right after it is built');
});

test('the real build() makes a live page: the page exposes the hello and the link handlers start.js calls', async () => {
  const { api } = await buildPage();
  assert.equal(typeof api.hello, 'function', 'the page takes the hello (start.js calls ui.hello)');
  assert.equal(typeof api.linkUp, 'function', 'the page takes the link back (start.js calls ui.linkUp)');
});
