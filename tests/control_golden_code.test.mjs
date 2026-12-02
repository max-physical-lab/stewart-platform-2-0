// The golden table's code views (control_golden_code.mjs), on the cases a pin must not be satisfied by: a comment (also one with no
// space before it), a string that spells the call, a dead branch, the code after a return, a callback that differs from the pin's.
// The real pins are checked in control_golden_messages.test.mjs; these cases are what the check must refuse.
import assert from 'node:assert/strict';
import test from 'node:test';
import { callRuns, callsOf, candidateLinesOf, codeOf } from './control_golden_code.mjs';

const PIN = "link.send({ type: 'move', target, speed })";

test('a comment is blanked, also one with no space before it: the call in it does not count', () => {
  assert.ok(!codeOf("void 0;//link.send({ type: 'move', target, speed })").includes('link.send'));
  assert.ok(!codeOf("/* link.send({ type: 'move', target, speed }) */ void 0;").includes('link.send'));
  assert.equal(codeOf('a();\n// b()\nc();').split('\n').length, 3, 'line breaks kept');
  assert.deepEqual(callsOf("void 0;//link.send({ type: 'move', target, speed })"), []);
});

test('a string that spells the call is not a call', () => {
  assert.deepEqual(callsOf(`const s = "link.send({ type: 'move', target, speed })";`), []);
  assert.deepEqual(callsOf("const s = `${x}link.send({ type: 'move', target, speed })`;"), []);
});

test('a dead branch does not count: if (false), if (true) else, a 0 loop, a && with a false left, a code after return', () => {
  assert.deepEqual(callsOf(`if (false) { link.send({ type: 'move', target, speed }); }`), []);
  assert.deepEqual(callsOf(`if (0) link.send({ type: 'move', target, speed });`), []);
  assert.deepEqual(callsOf(`if (true) void 0; else link.send({ type: 'move', target, speed });`), []);
  assert.deepEqual(callsOf(`while (0) link.send({ type: 'move', target, speed });`), []);
  assert.deepEqual(callsOf(`false && link.send({ type: 'move', target, speed });`), []);
  assert.deepEqual(callsOf(`function f() { return 1; link.send({ type: 'move', target, speed }); }`), []);
  assert.deepEqual(callsOf(`if (x) { link.send({ type: 'move', target, speed }); }`).length, 1, 'a branch that may run counts');
});

test('a pin is the whole call: its callback arguments are part of it', () => {
  const real = `cmd.run(link.send, 'move', null, { target, speed }, (r) => refusals.refused(r));`;
  assert.ok(callsOf(real).includes("cmd.run(link.send, 'move', null, { target, speed }, (r) => refusals.refused(r))"));
  const nop = `cmd.run(link.send, 'move', null, { target, speed }, () => {});`;
  const pin = "cmd.run(link.send, 'move', null, { target, speed }, (r) => refusals.refused(r))";
  assert.deepEqual(callsOf(nop).includes(pin), false, 'a silent callback is not the pin');
  assert.deepEqual(callsOf(nop).includes("cmd.run(link.send, 'move', null, { target, speed }"), false, 'a prefix is not the call');
});

test('a call that runs is found, with its whitespace normalized; a direct call and a method call alike', () => {
  assert.ok(callsOf(`  link.send(  { type: 'move', target, speed }  );`).includes("link.send( { type: 'move', target, speed } )"));
  assert.equal(callsOf(`if (y) {\n  ${PIN};\n}`).length, 1);
});

test('the real pins: the check passes for a call in main.js and refuses a commented one', () => {
  assert.equal(callRuns('main.js', "sim('pause', { on })"), true);
  assert.equal(callRuns('main.js', "sim('nonexistent', { on })"), false);
});

test('a candidate: a sender, a literal type key, JSON text that spells the key, cmd.run; a bare JSON.parse is not', () => {
  const lines = (src) => [...candidateLinesOf(codeOf(src))];
  assert.deepEqual(lines(`JSON.parse('{"type":"sim"}');`), [1], 'JSON text that spells the key builds a message');
  assert.deepEqual(lines('JSON.parse(`{"type":"${k}"}`);'), [1], 'a template that spells the key builds a message');
  assert.deepEqual(lines(`Object.fromEntries([['type', 'sim']]);`), [1], 'a literal type key in fromEntries');
  assert.deepEqual(lines(`cmd.run(send, 'move', null, {}, () => {});`), [1], 'a cmd.run call is a candidate');
  assert.deepEqual(lines('JSON.parse(x);'), [], 'a JSON.parse of a value we cannot read is not a candidate');
});

// the dead-branch test is folded too: a constant test is a literal, `!` of one, or a comparison of two literals (review 6); a test that
// is not constant (a variable) is live. Not a reachability analysis: nothing else is folded.
test('a constant test folds: !true, 1 === 2, !false, a comparison of literals; a variable test is live', () => {
  assert.deepEqual(callsOf("if (!true) cmd.run(s, 'x');"), [], '!true is false: dead');
  assert.deepEqual(callsOf("if (1 === 2) cmd.run(s, 'x');"), [], '1 === 2 is false: dead');
  assert.deepEqual(callsOf("while (!true) cmd.run(s, 'x');"), [], 'a loop on a false constant');
  assert.deepEqual(callsOf("const v = 2 < 1 && cmd.run(s, 'x');"), [], 'a && with a false comparison on the left');
  assert.equal(callsOf("if (!false) cmd.run(s, 'x');").length, 1, '!false is true: live');
  assert.equal(callsOf("if (1 !== 2) cmd.run(s, 'x');").length, 1, '1 !== 2 is true: live');
  assert.equal(callsOf("if (x === 2) cmd.run(s, 'x');").length, 1, 'a variable test is live');
});
