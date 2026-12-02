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

// a call's callee name: bindLock(…) -> 'bindLock'; cmd.run(…) -> 'cmd.run'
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
const isFunction = (n) => ts.isArrowFunction(n) || ts.isFunctionDeclaration(n) || ts.isFunctionExpression(n) || ts.isMethodDeclaration(n);
const boundBy = (node) => {
  for (let p = node.parent; p; p = p.parent) if (ts.isCallExpression(p) && calleeOf(p) === 'bindLock') return true; // wrapped in a bindLock
  for (let p = node.parent; p; p = p.parent) if (isFunction(p)) return /\.why\(/.test(p.getText()); // the nearest function asks the gate
  return false;
};

// the sends the gate does not bind, each with its reason (a code fragment on one line of its file). A stale entry fails the test.
const EXEMPT = [
  { file: 'calibrate/legs.js', needle: 'cmd.run(send, type, action, values', why: 'the legs card\'s one sender (out): its buttons (Set, Zero all legs, the trims) are bound where built' },
  { file: 'calibrate/vision.js', needle: 'cmd.run(send, \'cal\', \'vision.live\'', why: 'the Live switch\'s onChange: each of its Live | Off buttons is bound (bindLock in vision.js); the switch is built before its change' },
  { file: 'calibrate/vision.js', needle: 'cmd.run(send, \'calrun\', \'vision.follow\'', why: 'the Follow toggle\'s onChange: the toggle is bound after it is built (bindLock on follow.root)' },
  { file: 'panels/legs.js', needle: 'cmd.run(send, type, action, values, refuse', why: 'legsPanel\'s one sender (attempt): arrive, roundtrip, move all, pause and resume are bound where built (panels/legs.js bindLock)' },
  { file: 'scriptcard.js', needle: 'cmd.run(send, \'script\', null, { name: mine }', why: 'Run\'s callback: runBtn is bound (bindLock(runBtn, gate, \'script\')) and run() is its only caller' },
  { file: 'scriptcard.js', needle: 'cmd.run(send, \'stopScript\'', why: 'Stop\'s callback: stopBtn is bound (bindLock: the link only)' },
  { file: 'power.js', needle: 'cmd.run(send, \'power\', action', why: 'the power card\'s one sender (act): Enable, Clear, Release and Reboot are locked in paint() from the gate; E-stop is bound' },
  { file: 'power.js', needle: 'cmd.run(send, \'calrun\', \'zero.apply\', { source: \'landing\'', why: 'Confirm landing: locked in paint() by the gate\'s Enable reason (landBtn)' },
  { file: 'main.js', needle: 'cmd.run(link.send, \'move\'', why: 'Go: move.gate(gate.why(\'move\')) locks it (move.js lockNode)' },
  { file: 'main.js', needle: 'cmd.run(link.send, \'sim\', action', why: 'the simulated world\'s one sender: each sim control is bound or gated where it is built (pause.js, catch, disturb)' },
  { file: 'main.js', needle: 'cmd.run(link.send, \'stream\'', why: 'a streamed target: the sliders are locked by pose.lock(gate.why(\'stream\')); the drag streams while it is allowed' },
  { file: 'main.js', needle: 'cmd.run(link.send, \'mode\'', why: 'the mode switch\'s send: lockModes(sw, gate.why) locks the mode buttons' },
  { file: 'sync.js', needle: 'cmd.run(send, \'ranges\'', why: 'the sliders\' reachable-interval query, not a control (the sliders are locked by the pose)' },
  { file: 'lease.js', needle: 'cmd.run(send, \'claim\', m.action', why: 'the lease protocol (take, release): never gated; the lease is what the gate reads' },
  { file: 'lease.js', needle: 'cmd.run(send, \'claim\', null', why: 'the lease renewal on the page\'s own clock while it drives: never gated (the lease is what the gate reads)' },
  { file: 'compare/shadow.js', needle: 'cmd.run(send, \'shadow\', \'on\'', why: 'shadow on: a lease-free row with no state the gate holds; sent by the shadow\'s own sync' },
  { file: 'compare/window.js', needle: 'cmd.run(send, \'shadow\', btn.dataset.next', why: 'shadow on/off: a lease-free row with no state the gate holds' },
  { file: 'disturb/pins.js', needle: 'cmd.run(send, \'sim\', \'undisturb\'', why: 'sim.undisturb: free and taken while paused, so only the link holds it (the gate gives null but the link)' },
  { file: 'disturb/card.js', needle: 'cmd.run(send, \'sim\', \'undisturb\'', why: 'sim.undisturb (End loads): free and taken while paused, so only the link holds it' },
];

test('bindLock is called at no fewer than 17 sites, each one a control built on the gate', () => {
  const sites = calls('bindLock');
  assert.ok(sites.length >= 17, `bindLock call sites: ${sites.length}`);
});

test('every cmd.run site is bound to the gate, or in EXEMPT with its reason (and every EXEMPT entry still matches one site)', () => {
  const sites = calls('cmd.run');
  const used = new Map();
  const unbound = [];
  for (const { file, node } of sites) {
    const text = node.getText();
    const hit = EXEMPT.find((e) => e.file === file && text.includes(e.needle));
    if (hit) { used.set(hit, (used.get(hit) ?? 0) + 1); continue; }
    if (!boundBy(node)) unbound.push(`${file}: ${text.slice(0, 90)}`);
  }
  assert.deepEqual(unbound, [], 'a cmd.run site the gate does not bind (bind it, or EXEMPT it with a reason)');
  for (const e of EXEMPT) {
    assert.ok(e.why.length >= 40, `${e.file}: the reason is too short`);
    assert.ok(used.has(e), `EXEMPT entry matches no cmd.run site: ${e.file} ${e.needle}`);
  }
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

test('the E-stop is locked while the link is down, and only then (a stop is the link\'s alone)', () => {
  let up = false;
  const gate = createGate(() => ({ up, paused: true, off: true, state: 'off', lead: '#2 agent', readiness: null, row: rowOf }));
  const card = { body: [] };
  powerCard({ add: (c) => { Object.assign(card, c); return { root: document.createElement('section') }; } }, () => {}, { gate });
  const stop = [...card.body.flatMap((n) => [n, ...n.all()])].find((n) => n.textContent === 'E-stop');
  assert.equal(stop.getAttribute('aria-disabled'), 'true', 'down: locked');
  assert.equal(stop.title, WHY.down);
  up = true;
  gate.changed();
  assert.equal(stop.getAttribute('aria-disabled'), null, 'up, paused, off, led by another page: still pressable');
});
