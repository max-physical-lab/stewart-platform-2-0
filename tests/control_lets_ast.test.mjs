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
const letNames = (stmts) => stmts.filter((s) => s.type === 'VariableDeclaration' && s.kind === 'let')
  .flatMap((s) => s.declarations.map((d) => d.id.name));

test('no module-level let in web/control: every shared value is an owned const object (ALLOW_MODULE is empty)', () => {
  const found = [];
  for (const file of jsFiles(CONTROL)) {
    for (const name of letNames(ast(file).body)) {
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
  const names = letNames(build.declaration.body.body);
  assert.deepEqual([...names].sort(), [...ALLOW_BUILD.keys()].sort(),
    'build()\'s lets changed: justify the new one in ALLOW_BUILD (single owner, read by no other module), or move it into an owned object');
  for (const [name, reason] of ALLOW_BUILD) assert.ok(reason.length > 20, `${name}: the reason is one line of substance`);
});
