// The page's mutable state, pinned by AST (Phase 5 acceptance: no shared mutable variable). No module-level `let` anywhere in
// web/control: a value shared across functions lives in an owned const object (a store slice, a controller, a factory instance).
// build()'s own top-level lets are exactly the allow-listed names, each with the reason it is single-owner and read by no other module.
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from 'acorn';

const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));

// 'file:name' → reason. Empty on purpose: a module-level let is never allowed (a const owned object is the form).
const ALLOW_MODULE = new Map();

// build()'s own lets (web/control/page.js): each is late-bound or single-closure, and no other module reads it.
const ALLOW_BUILD = new Map([
  ['playback', 'the Recorder\'s playback (web/control/playback/), made once the bus is; read by the desk obstacles, the Recorder\'s callbacks and the forget step of build only'],
  ['deep', 'the ?play= run named in the URL, opened on the first hello and then cleared; read by the hello handler of build only'],
  ['bar', 'the bar card, set once below; read by the desk obstacles and the layout (build\'s closures)'],
  ['lib', 'the Components card, set once below; read by the layout and the lib fab (build\'s closures)'],
  ['ball', 'the simulated ball, rebuilt on a new plant at hello; read by the frames of build only'],
  ['plateTop', 'the plant\'s plate height at the last hello; compared at the next one'],
  ['shown', 'the last drawn pose and joints (the redraw check); written and read by the frame handler only'],
  ['h', 'the latest hello (the words and the instruments read it); set by the hello handlers of build only'],
  ['powered', 'the power last applied to the ghost (the frame handler)'],
  ['modes', 'the host\'s mode list from hello (the mode switch and follow read it); set by the modes hello only'],
  ['pose', 'the pose panel, late-bound: built below; the wiring above reads it only inside callbacks'],
  ['inspect', 'the inspect panel, late-bound: built below; the pick and move wiring read it inside callbacks'],
  ['pick', 'the pick panel, late-bound: attachPick needs inspect.show; inspect\'s callbacks read it after attach'],
  ['refit', 'the phone\'s refit, late-bound: phoneShell\'s onCover needs it before frameIn returns it'],
]);

function jsFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((d) => (d.isDirectory() ? jsFiles(join(dir, d.name))
    : d.name.endsWith('.js') ? [join(dir, d.name)] : []));
}
const ast = (file) => parse(readFileSync(file, 'utf8'), { ecmaVersion: 'latest', sourceType: 'module' });
// The names a scope declares by let or var: through blocks (a var is hoisted out of them), never through a function or a class (their
// own scope). A let in a loop head belongs to the loop. A const is the owned form the page wants, so it is not listed.
const FN = /Function|Class/;
const patternNames = (p) => (!p ? [] : p.type === 'Identifier' ? [p.name]
  : p.type === 'ObjectPattern' ? p.properties.flatMap((q) => patternNames(q.type === 'RestElement' ? q.argument : q.value))
  : p.type === 'ArrayPattern' ? p.elements.flatMap(patternNames)
  : p.type === 'RestElement' ? patternNames(p.argument)
  : p.type === 'AssignmentPattern' ? patternNames(p.left) : []);
export function scopedNames(node, out = []) {
  if (!node || typeof node.type !== 'string' || FN.test(node.type)) return out;
  if (node.type === 'VariableDeclaration' && node.kind !== 'const') for (const d of node.declarations) out.push(...patternNames(d.id));
  for (const [k, v] of Object.entries(node)) {
    if (/^For(In|Of)?Statement$/.test(node.type) && (k === 'init' || k === 'left') && v?.type === 'VariableDeclaration' && v.kind === 'let') continue;
    if (Array.isArray(v)) v.forEach((x) => scopedNames(x, out));
    else if (v && typeof v.type === 'string') scopedNames(v, out);
  }
  return out;
}

test('no module-level let in web/control: every shared value is an owned const object (ALLOW_MODULE is empty)', () => {
  const found = [];
  for (const file of jsFiles(CONTROL)) {
    for (const name of scopedNames(ast(file))) {
      const key = `${relative(CONTROL, file)}:${name}`;
      if (!ALLOW_MODULE.has(key)) found.push(key);
    }
  }
  assert.deepEqual(found, [], 'a module-level let: make it a const owned object (a store slice, a controller, a factory instance)');
});

test('build() in page.js: its own top-level lets are exactly ALLOW_BUILD, each with a reason', () => {
  const body = ast(join(CONTROL, 'page.js')).body;
  const build = body.find((s) => s.type === 'ExportNamedDeclaration' && s.declaration?.id?.name === 'build');
  assert.ok(build, 'page.js exports build');
  const names = scopedNames(build.declaration.body);
  assert.deepEqual([...names].sort(), [...ALLOW_BUILD.keys()].sort(),
    'build()\'s lets changed: justify the new one in ALLOW_BUILD (single owner, read by no other module), or move it into an owned object');
  for (const [name, reason] of ALLOW_BUILD) assert.ok(reason.length > 20, `${name}: the reason is one line of substance`);
});

// The probes the walk must read (each is a module-level binding the page would share): an export, a var inside a block, a var in a loop
// head, a var in try and in switch, a destructured let, several in one declaration. Each must be found; the MUST_PASS forms must not.
const MUST_FAIL = [
  ['export let a = 1;', 'a'],
  ['if (x) { var v = 1; }', 'v'],
  ['for (var i = 0; i < 2; i++) {}', 'i'],
  ['try { var t = 1; } catch (e) {}', 't'],
  ['switch (k) { case 1: var s = 1; }', 's'],
  ['let { p, q: [r] } = o;', 'p'],
  ['let a = 1, b = 2;', 'b'],
  ['export var w = 1;', 'w'],
];
const MUST_PASS = [
  'function f() { let a = 1; var b = 2; }', // a function's own scope
  'const c = 1;', // an owned const is the form the page wants
  'for (let i = 0; i < 2; i++) {}', // a loop head's let is the loop's own
  'class K { m() { var q = 1; } }', // a class method's scope
  'const g = () => { let z = 1; };', // an arrow's scope
];
const moduleNames = (src) => scopedNames(parse(src, { ecmaVersion: 'latest', sourceType: 'module' }));
test('the walk finds each module-level binding the page would share (exports, vars in blocks, loop heads, try, switch, patterns)', () => {
  for (const [src, name] of MUST_FAIL) assert.ok(moduleNames(src).includes(name), `not read: ${src}`);
});
test('the walk ignores what is not module-level state: function and class scopes, a loop head\'s let, a const', () => {
  for (const src of MUST_PASS) assert.deepEqual(moduleNames(src), [], src);
});
