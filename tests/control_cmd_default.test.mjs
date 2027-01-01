import { WINDOWS } from '../web/control/plan.js';
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The refusal path of every page command (web/control/proto/cmd.js run). A refusal this page decides (a row this machine does not have, a value its
// bounds refuse) goes to the page's sink (refusals.js: the same route as the host's own refusal) when the call gives no onRefused, so no
// command is refused silently. A call may give its own onRefused. Table-driven over the call sites.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { parse } from 'acorn';
import { install } from 'hwc/test-dom.mjs';
import { VERB_ROWS } from './control_rows.mjs';
import { cmd } from 'hwc/control/proto/cmd.js';
import { makeRefusals } from 'hwc/control/refusals.js';
import { ownerIndex, routeIn } from 'hwc/control/window/defineWindow.js';
const route = (re, action, widget) => routeIn(ownerIndex(WINDOWS), re, action, widget); // the page's routing (refusals.js, over WINDOWS)
import { setVerbs } from 'hwc/control/verbmsg.js';

install();
const { scriptCard } = await import('../web/control/scriptcard.js');
const CONTROL = fileURLToPath(new URL('../web/control/', import.meta.url));
const HWC_CONTROL = `${process.env.HWC_WEB}/control`; // the page's shared modules now live in hwc (tools/node-test.sh sets HWC_WEB)
const without = (type, action = null) => VERB_ROWS.filter((r) => !(r.type === type && (r.action ?? null) === action));

test('a refusal with no onRefused goes to the page sink in the host\'s shape: nothing is sent, and the route is the card\'s', () => {
  setVerbs(without('stopScript'));
  const got = [], sent = [];
  cmd.setRefusalSink((r) => got.push(r));
  assert.equal(cmd.run((m) => sent.push(m), 'stopScript'), false);
  assert.equal(sent.length, 0);
  assert.equal(got.length, 1);
  assert.deepEqual(Object.keys(got[0]).sort(), ['code', 'message', 're']); // no widget: the row is missing
  assert.equal(got[0].re, 'stopScript');
  assert.equal(route(got[0].re, got[0].action, got[0].widget), 'target');
  cmd.setRefusalSink(null);
});

test('with no sink and no onRefused a refused command throws: the page never drops one silently', () => {
  setVerbs(without('stopScript'));
  cmd.setRefusalSink(null);
  assert.throws(() => cmd.run(() => assert.fail('must not send'), 'stopScript'), RangeError);
});

test('a call\'s own onRefused takes the refusal instead of the page sink', () => {
  setVerbs(without('stopScript'));
  const own = [], page = [];
  cmd.setRefusalSink((r) => page.push(r));
  cmd.run(() => assert.fail('must not send'), 'stopScript', null, {}, (r) => own.push(r));
  assert.equal(own.length, 1);
  assert.equal(page.length, 0);
  cmd.setRefusalSink(null);
});

// The call sites of cmd.run with no onRefused of their own (web/control, Phase 1 review): the command each sends, and the place its
// refusal shows on (refusals.js route; null is the page fallback). A machine without the row refuses it: the refusal must reach that place.
const SITES = [
  ['lease.js:51', 'claim', null, { who: 'x' }, 'console'],
  ['scriptcard.js:25 (Run)', 'script', null, { name: 'routine', routine: 'sway' }, 'target'],
  ['scriptcard.js:28 (Stop)', 'stopScript', null, {}, 'target'],
  ['scriptcard.js:52 (loop)', 'script', null, { name: 'routine', routine: 'sway' }, 'target'],
  ['main.js:92 (ranges)', 'ranges', null, { pose: [0, 0, 0, 0, 0, 0], box: null }, 'target'],
  ['main.js:151 (stream)', 'stream', null, { target: [0, 0, 0, 0, 0, 0] }, 'target'],
  ['power.js:45', 'power', 'enable', {}, 'power'],
  ['power/recovery.js (×)', 'calrun', 'dismiss', {}, 'power'],
  ['power/recovery.js (Calibrate)', 'calrun', 'recalibrate', {}, 'power'],
];

for (const [site, type, action, values, place] of SITES) {
  test(`${site}: a machine without the row shows the refusal on its route (${place ?? 'the page fallback'})`, () => {
    setVerbs(without(type, action));
    const got = [];
    cmd.setRefusalSink((r) => got.push(r));
    assert.equal(cmd.run(() => assert.fail('must not send'), type, action, values), false);
    assert.equal(got.length, 1);
    assert.equal(got[0].re, type);
    assert.equal(got[0].action ?? null, action);
    assert.equal(route(got[0].re, got[0].action, got[0].widget), place);
    cmd.setRefusalSink(null);
    setVerbs(VERB_ROWS);
  });
}

test('the Script card\'s Stop, end to end: the host-less refusal lands in the card (refusals.js → scriptCard.failed)', () => {
  setVerbs(without('stopScript'));
  const alerts = [];
  const card = scriptCard(() => assert.fail('must not send'), undefined, laneFor());
  // the target window owns Stop (web/control/window/registry.js): its refused hands a script command to the Script part (web/control/main.js)
  makeRefusals({ registry: WINDOWS, windows: new Map([['target', { refused: (t, a) => card.failed(t, a) }]]), fallback: (t) => alerts.push(t), mode: () => 'stream' });
  // (makeRefusals installs the page sink: no setRefusalSink here)
  const stop = card.root.querySelectorAll('button').find((b) => b.textContent === 'Stop');
  stop.dispatchEvent(new Event('click'));
  assert.match(card.root.textContent, /Not available/); // the page's words for a control this machine does not have (plain.js, not_on_kind)
  assert.deepEqual(alerts, []); // the Script card shows it: not the page fallback
  cmd.setRefusalSink(null);
  setVerbs(VERB_ROWS);
});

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

test('the guard reads an empty-function refusal as silent, and not an explicit sink', () => {
  assert.deepEqual(silentRuns('cmd.run(s, \'cal\', \'x\', {}, () => {});'), [1]);
  assert.deepEqual(silentRuns('cmd.run(s, \'cal\', \'x\', {}, (r) => say(r.message));'), []);
  assert.deepEqual(silentRuns('cmd.run(s, \'cal\', \'x\');'), []); // no fifth argument: the page sink
});

test('no cmd.run under web/control hides a refusal with an empty function', () => {
  const hits = [
    ...modules(CONTROL).flatMap((p) => silentRuns(readFileSync(p, 'utf8')).map((l) => `${relative(CONTROL, p)}:${l}`)),
    ...modules(HWC_CONTROL).flatMap((p) => silentRuns(readFileSync(p, 'utf8')).map((l) => `hwc/control/${relative(HWC_CONTROL, p)}:${l}`)),
  ];
  assert.deepEqual(hits, []);
});
