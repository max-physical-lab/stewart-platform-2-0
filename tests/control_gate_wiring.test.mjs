// The gate's wiring, read from the page's source (AST, typescript): every page command the control code sends (cmd.run) is either bound
// to the gate (an enclosing bindLock call, or a function that asks the gate before it sends) or in EXEMPT below with its reason. The
// bindLock call sites are counted the same way. Plus the behaviour of the pieces review 12-02 named: the script loop, the pause's
// paused(), the E-stop's lock, and main.js's lock() (the gate's changed(), which every change calls).
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import test from 'node:test';
import ts from 'typescript';
import { install } from './fake_dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { inflight } from '../web/control/proto/inflight.js';

install();
useVerbRows();
globalThis.requestAnimationFrame ??= () => 0;
const { createGate, WHY } = await import('../web/control/gate/gate.js');
const { rowOf } = await import('../web/control/verbmsg.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { pauseControl } = await import('../web/control/pause.js');
const { powerCard } = await import('../web/control/power.js');

const CONTROL = new URL('../web/control/', import.meta.url).pathname;
const files = (dir) => readdirSync(dir).flatMap((n) => {
  const p = join(dir, n);
  return statSync(p).isDirectory() ? files(p) : p.endsWith('.js') ? [p] : [];
});
const parsed = files(CONTROL).map((p) => [relative(CONTROL, p), ts.createSourceFile(p, readFileSync(p, 'utf8'), ts.ScriptTarget.Latest, true)]);

// a call's callee name: bindLock(…) -> 'bindLock'; cmd.run(…) -> 'cmd.run'; gate.why(…) -> 'why'; x.send(…) -> 'x.send'
const calleeOf = (c) => {
  const e = c.expression;
  if (ts.isIdentifier(e)) return e.text;
  if (ts.isPropertyAccessExpression(e) && ts.isIdentifier(e.expression)) return `${e.expression.text}.${e.name.text}`;
  return null;
};
const calls = (name) => parsed.flatMap(([file, sf]) => {
  const out = [];
  const visit = (n) => { if (ts.isCallExpression(n) && calleeOf(n) === name) out.push({ file, node: n }); ts.forEachChild(n, visit); };
  visit(sf);
  return out;
});
// a call-site id: file:line (the 1-based line of the call's start). An EXEMPT or RAW_SEND entry is pinned to one site, so an edit that
// moves or adds a site fails until its reason is read again.
const idOf = (file, node) => `${file}:${node.getSourceFile().getLineAndCharacterOfPosition(node.getStart()).line + 1}`;
const isFunction = (n) => ts.isArrowFunction(n) || ts.isFunctionDeclaration(n) || ts.isFunctionExpression(n) || ts.isMethodDeclaration(n);
// the verb key a cmd.run names: cmd.run(send, type, action, …): 'type' or 'type.action' (null when the type or a non-null action is a variable)
const keyOf = (c) => {
  const [, t, a] = c.arguments;
  if (!t || !ts.isStringLiteral(t)) return null;
  if (a === undefined || a.kind === ts.SyntaxKind.NullKeyword) return t.text;
  return ts.isStringLiteral(a) ? `${t.text}.${a.text}` : null;
};
// the literal keys of the .why(…) calls inside a function (the gate asked for them)
const whysIn = (fn) => {
  const keys = [];
  const visit = (n) => {
    if (ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression) && n.expression.name.text === 'why' && n.arguments[0] && ts.isStringLiteral(n.arguments[0])) keys.push(n.arguments[0].text);
    ts.forEachChild(n, visit);
  };
  visit(fn);
  return keys;
};
// bound: wrapped in a bindLock call, or the nearest function asks the gate for this command's own verb key
const boundBy = (node) => {
  for (let p = node.parent; p; p = p.parent) if (ts.isCallExpression(p) && calleeOf(p) === 'bindLock') return true;
  const key = keyOf(node);
  for (let p = node.parent; p; p = p.parent) if (isFunction(p)) return key !== null && whysIn(p).includes(key);
  return false;
};

// the bindLock call sites, pinned per file (an exact count: a site added or removed is a change the list must show)
const BIND_SITES = {
  'calibrate/history.js': 3, 'calibrate/job.js': 2, 'calibrate/legs.js': 4, 'calibrate/vision.js': 5, 'console.js': 1,
  'disturb/card.js': 1, 'panels/legs.js': 5, 'scriptcard.js': 2,
};

// the cmd.run sites the gate does not bind, each pinned by call-site id with its reason
const EXEMPT = {
  'calibrate/legs.js:34': 'the legs card\'s one sender (out): its buttons (Set, Zero all legs, the trims) are bound where built',
  'calibrate/panel.js:51': 'read(action): the gate holds a read (gate.why(`cal.${action}`)) before the call; the action is a variable here, so the guard is not a literal',
  'calibrate/vision.js:50': 'the Live switch\'s onChange: each of its Live | Off buttons is bound (bindLock in vision.js); the switch is built before its change',
  'calibrate/vision.js:56': 'the Follow toggle\'s onChange: the toggle is bound after it is built (bindLock on follow.root)',
  'compare/shadow.js:33': 'shadow on: a lease-free row with no state the gate holds; sent by the shadow\'s own sync',
  'compare/window.js:41': 'shadow on/off: a lease-free row with no state the gate holds',
  'disturb/card.js:29': 'sim.undisturb (End loads): free and taken while paused, so only the link holds it (the gate gives null but the link)',
  'disturb/pins.js:47': 'sim.undisturb (a pin\'s ✕): free and taken while paused, so only the link holds it',
  'lease.js:36': 'the lease protocol (take, release): never gated; the lease is what the gate reads',
  'lease.js:56': 'the lease renewal on the page\'s own clock while it drives: never gated (the lease is what the gate reads)',
  'main.js:91': 'Go: move.gate(gate.why(\'move\')) locks the Go button (move.js lockNode); the send is the move panel\'s go',
  'main.js:117': 'the simulated world\'s one sender (sim(action, values)): each sim control is bound or gated where it is built (pause.js, catch, disturb)',
  'main.js:154': 'a streamed target: the sliders are locked by pose.lock(gate.why(\'stream\')); the drag streams while it is allowed',
  'main.js:175': 'the mode switch\'s send: lockModes(sw, gate.why) locks the mode buttons',
  'panels/legs.js:46': 'legsPanel\'s one sender (attempt): arrive, roundtrip, move all, pause and resume are bound where built (panels/legs.js bindLock)',
  'power.js:48': 'the power card\'s one sender (act): Enable, Clear, Release and Reboot are locked in paint() from the gate (gate.why in paint)',
  'power.js:60': 'Confirm landing: locked in paint() by the gate\'s Enable reason (landBtn)',
  'scriptcard.js:44': 'Run\'s callback: runBtn is bound (bindLock(runBtn, gate, \'script\')) and run() is its only caller',
  'scriptcard.js:48': 'Stop\'s callback: stopBtn is bound (bindLock: the link only)',
  'sync.js:88': 'the sliders\' reachable-interval query, not a control (the sliders are locked by the pose)',
};

// the sends that are not cmd.run: each a call of a page `send` (a raw send), pinned by call-site id with its reason
const RAW_SENDS = {
  'proto/cmd.js:64': 'the one wire send: cmd.run hands its built message to the caller\'s send',
  'link.js:61': 'the link\'s own transport (line.send): the wire itself',
  'disturb/card.js:71': 'Apply: a message built by cmd.build (command()) and sent with its own refusal; the Apply button is bound to sim.disturb',
  'disturb/gmodel.js:39': 'a continuous hand (sim.disturb / sim.stream, sendBuilt): built by cmd.build, no per-message answer (inflight does not apply); GAP: a hand is not gated where it starts (a paused drag is refused by the host and shown)',
  'drag.js:62': 'a local pose pump (onDrag): not a wire send; the stream is sent by main.js (cmd.run(link.send, \'stream\'))',
  'move.js:45': 'the move panel\'s go (an injected send): main.js passes a function that calls cmd.run(link.send, \'move\')',
  'pause.js:54': 'the pause control\'s ask (an injected send): main.js passes (on) => sim(\'pause\', {on}) (cmd.run, main.js:117)',
  'target.js:162': 'the target\'s pump: a local send of its own question (the ranges / preview query), not a command',
};

test('bindLock is called at exactly the pinned sites (per file); a site added or removed fails until BIND_SITES is updated', () => {
  const per = {};
  for (const { file } of calls('bindLock')) per[file] = (per[file] ?? 0) + 1;
  assert.deepEqual(per, BIND_SITES);
  assert.equal(Object.values(BIND_SITES).reduce((a, b) => a + b, 0), 23);
});

test('every cmd.run site is bound to the gate (its verb key asked by its function, or a bindLock), or EXEMPT by call-site id with its reason', () => {
  const unbound = [], stale = [];
  const used = new Set();
  for (const { file, node } of calls('cmd.run')) {
    const id = idOf(file, node);
    if (EXEMPT[id] !== undefined) { used.add(id); if (boundBy(node)) stale.push(`${id} is bound: drop its EXEMPT entry`); continue; }
    if (!boundBy(node)) unbound.push(`${id}: ${node.getText().slice(0, 90)}`);
  }
  assert.deepEqual(stale, [], 'an EXEMPT entry the gate already binds (the exemption is stale)');
  assert.deepEqual(unbound, [], 'a cmd.run the gate does not bind (bind it, or pin it in EXEMPT with its reason)');
  for (const [id, why] of Object.entries(EXEMPT)) {
    assert.ok(why.length >= 40, `${id}: the reason is too short`);
    assert.ok(used.has(id), `EXEMPT pins no cmd.run site: ${id}`);
  }
});

test('every raw send( call is pinned by call-site id (a message the page sends without cmd.run needs its reason)', () => {
  const found = [];
  for (const [file, sf] of parsed) {
    const visit = (n) => {
      if (ts.isCallExpression(n)) {
        const c = calleeOf(n);
        if (c === 'send' || (c !== null && /\.send$/.test(c))) found.push(idOf(file, n));
      }
      ts.forEachChild(n, visit);
    };
    visit(sf);
  }
  assert.deepEqual(found.sort(), Object.keys(RAW_SENDS).sort(), 'the raw sends: pin each new one in RAW_SENDS (with its reason), or route it through cmd.run');
  for (const [id, why] of Object.entries(RAW_SENDS)) assert.ok(why.length >= 40, `${id}: the reason is too short`);
});

test('main.js: lock() calls the gate\'s changed() (every page change repaints the bound controls)', () => {
  const src = readFileSync(join(CONTROL, 'main.js'), 'utf8');
  const body = src.slice(src.indexOf('const lock = () => {'), src.indexOf('\n  };', src.indexOf('const lock = () => {')));
  assert.ok(/gate\.changed\(\)/.test(body), 'lock() calls gate.changed()');
});

test('start.js: the link coming back calls the page\'s lock, so a Stop is not left locked until the hello', () => {
  const src = readFileSync(join(CONTROL, 'start.js'), 'utf8');
  assert.ok(/onOpen: tell\(\(\) => \{[^}]*ui\?\.lock\(\)/.test(src), 'onOpen calls ui.lock()');
});

test('the script loop stops with the gate\'s reason, and sends no Run, while the gate holds the Run (paused)', () => {
  const facts = { up: true, paused: false, state: 'on', lead: null, readiness: null };
  const gate = createGate(() => ({ ...facts, off: facts.state !== 'on', row: rowOf }));
  const sent = [];
  const c = scriptCard((m) => sent.push(m), gate);
  c.configure({ sway: 'sways' });
  c.root.querySelectorAll('input').find((i) => i.attrs.type === 'checkbox').checked = true; // loop
  c.root.querySelectorAll('button').find((b) => b.attrs['data-verb'] === 'script').dispatch('click');
  const running = { host: { script: { name: 'sway', elapsed: 1, T: 5 } } };
  confirmed(running);
  c.frame(running);
  facts.paused = true;
  c.frame({ host: { script: { name: 'sway', elapsed: 5.6, T: 5 } } }); // ended, past T + LOOP_REST: the loop would run it again
  assert.equal(sent.length, 1, 'the loop sends nothing while paused');
  assert.ok([c.root, ...c.root.all()].some((n) => n.textContent === WHY.paused), 'the reason is shown');
});

test('pause: paused() is true for paused, pausing and resuming, and false before the hello (no sim-paused body class)', () => {
  const pc = pauseControl(() => {});
  assert.equal(pc.paused(), false, 'before the hello: not paused');
  pc.hello({ paused: true, t: 0 });
  assert.equal(pc.paused(), true);
  pc.frame({ paused: false, t: 1 });
  assert.equal(pc.paused(), false);
  const src = readFileSync(join(CONTROL, 'pause.js'), 'utf8');
  assert.equal(src.includes('sim-paused'), false, 'the body class is gone: nothing reads it');
});

test('pause: its changed() is called on each repaint (the gate reads paused from it)', () => {
  let n = 0;
  const pc = pauseControl(() => {}, { changed: () => { n += 1; } });
  pc.hello({ paused: false, t: 0 });
  const after = n;
  pc.frame({ paused: true, t: 1 });
  assert.ok(n > after, 'a frame that changes the pause repaints and tells the gate');
});

test('the E-stop is never locked, the link down included (DV8): a press with no link is refused where it is shown', () => {
  let up = false;
  const gate = createGate(() => ({ up, paused: true, off: true, state: 'off', lead: '#2 agent', readiness: null, row: rowOf }));
  const card = { body: [] };
  powerCard({ add: (c) => { Object.assign(card, c); return { root: document.createElement('section') }; } }, () => {}, { gate });
  const stop = [...card.body.flatMap((n) => [n, ...n.all()])].find((n) => n.textContent === 'E-stop');
  assert.equal(stop.getAttribute('aria-disabled'), null, 'down: still pressable (DV8)');
  up = true;
  gate.changed();
  assert.equal(stop.getAttribute('aria-disabled'), null, 'up, paused, off, led by another page: still pressable');
});
