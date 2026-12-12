import { laneFor } from './control_lane.mjs';
// The gate's wiring, read from the page's source (AST, typescript). Scope and limit (stated, not chased): the guard checks that each page
// command is bound to the gate by its own verb, not that the verb's gate reason is the right one, and it does not judge an unused
// function that calls gate.why() and ignores the result (an adversarial shape: out of scope). What it does check:
//  - every cmd.run (the object's run, or a destructured or aliased one) is bound: its verb key is asked of the gate by a gate.why('key')
//    in its own function or an enclosing one, or it sits in a bindLock whose verb it is (EXEMPT pins the rest, by file, function, verb);
//  - every bindLock's key is the verb of the command it guards (the tag's verb, or the cmd.run's), or pinned as unverifiable (UNVERIFIED);
//  - bindLock is called at exactly the pinned sites per file; every raw send( is pinned (RAW_SENDS) with its reason;
//  - every bindLock takes the page's gate (the identifier gate, never a fresh openGate()); openGate() is a parameter default only;
//  - web/control/main.js gives the power card its two reasons, Enable's and Release's (power.enable, power.release).
// Pins are by file, enclosing function and verb, never by line: an edit that moves code does not break the suite.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import test from 'node:test';
import ts from 'typescript';
import { install } from './dom.mjs';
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

const calleeOf = (c) => {
  const e = c.expression;
  if (ts.isIdentifier(e)) return e.text;
  if (ts.isPropertyAccessExpression(e) && ts.isIdentifier(e.expression)) return `${e.expression.text}.${e.name.text}`;
  return null;
};
const isFunction = (n) => ts.isArrowFunction(n) || ts.isFunctionDeclaration(n) || ts.isFunctionExpression(n) || ts.isMethodDeclaration(n);
// the names this file calls cmd.run by: cmd.run itself, a destructured `const { run } = cmd`, a plain `const r = cmd.run`
const runNames = (sf) => {
  const names = new Set(['cmd.run']);
  const visit = (n) => {
    if (ts.isVariableDeclaration(n) && n.initializer) {
      if (ts.isObjectBindingPattern(n.name) && ts.isIdentifier(n.initializer) && n.initializer.text === 'cmd') {
        for (const el of n.name.elements) {
          const src = el.propertyName ?? el.name;
          if (ts.isIdentifier(src) && src.text === 'run' && ts.isIdentifier(el.name)) names.add(el.name.text);
        }
      } else if (ts.isIdentifier(n.name) && ts.isPropertyAccessExpression(n.initializer) && n.initializer.getText() === 'cmd.run') names.add(n.name.text);
    }
    ts.forEachChild(n, visit);
  };
  visit(sf);
  return names;
};
// every call in the page of the callee names (per file: an alias is that file's)
const callsIn = (name, sf, file) => {
  const out = [];
  const names = name === 'cmd.run' ? runNames(sf) : new Set([name]);
  const visit = (n) => { if (ts.isCallExpression(n) && names.has(calleeOf(n))) out.push({ file, node: n }); ts.forEachChild(n, visit); };
  visit(sf);
  return out;
};
const calls = (name) => parsed.flatMap(([file, sf]) => callsIn(name, sf, file));
// the enclosing function's name: a declaration's, a variable's (const f = () => …), a method's; '(anon)' for a callback
const fnName = (node) => {
  for (let p = node.parent; p; p = p.parent) {
    if (!isFunction(p)) continue;
    if (p.name && ts.isIdentifier(p.name)) return p.name.text;
    if (p.parent && ts.isVariableDeclaration(p.parent) && ts.isIdentifier(p.parent.name)) return p.parent.name.text;
    if (p.parent && ts.isPropertyAssignment(p.parent)) return p.parent.name.getText();
    return '(anon)';
  }
  return '(module)';
};
// the verb a cmd.run names: cmd.run(send, type, action, …): 'type' or 'type.action'; null when the type or a non-null action is a variable
const keyOf = (c) => {
  const [, t, a] = c.arguments;
  if (!t || !ts.isStringLiteral(t)) return null;
  if (a === undefined || a.kind === ts.SyntaxKind.NullKeyword) return t.text;
  return ts.isStringLiteral(a) ? `${t.text}.${a.text}` : null;
};
// the literal keys of gate.why('…') calls in a function (the receiver is the page's gate; another object's why() does not count)
const whysIn = (fn) => {
  const keys = [];
  const visit = (n) => {
    if (ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression) && n.expression.name.text === 'why'
      && ts.isIdentifier(n.expression.expression) && n.expression.expression.text === 'gate' && n.arguments[0] && ts.isStringLiteral(n.arguments[0])) {
      keys.push(n.arguments[0].text);
    }
    ts.forEachChild(n, visit);
  };
  visit(fn);
  return keys;
};
// bound: inside a bindLock call, or the key is asked of the gate by this function or any function around it (a refactor that moves the
// ask into an enclosing function is still asked)
const boundBy = (node) => {
  for (let p = node.parent; p; p = p.parent) if (ts.isCallExpression(p) && calleeOf(p) === 'bindLock') return true;
  const key = keyOf(node);
  if (key === null) return false;
  for (let p = node.parent; p; p = p.parent) if (isFunction(p) && whysIn(p).includes(key)) return true;
  return false;
};
// the verb a bindLock's first argument is: a tag(node, 'verb', widget) inside it, else the cmd.run inside it; undefined when neither
const verbOfBound = (first) => {
  let tagged;
  let run;
  const visit = (n) => {
    if (ts.isCallExpression(n)) {
      if (calleeOf(n) === 'tag' && tagged === undefined && n.arguments[1] && ts.isStringLiteral(n.arguments[1])) tagged = n.arguments[1].text;
      if (calleeOf(n) === 'cmd.run' && run === undefined) run = keyOf(n) ?? undefined;
    }
    ts.forEachChild(n, visit);
  };
  visit(first);
  return tagged ?? run;
};

// bindLock call sites per file: an exact count (a site added or removed is a change the list shows)
const BIND_SITES = {
  'calibrate/history.js': 3, 'calibrate/job.js': 3, 'calibrate/legs.js': 4, 'calibrate/vision.js': 5, 'calibrate/wiring.js': 1,
  'console/rate.js': 1, 'panels/fan.js': 3, 'panels/legs.js': 5, 'panels/recorder.js': 4, 'power/landing.js': 2, 'power.js': 1, 'script/detail.js': 1, 'script/editor.js': 1, 'script/rundata.js': 1, 'scriptcard.js': 2,
};
// a bindLock whose verb is not in its first argument (the button is built elsewhere: the verb is its builder's) is pinned by file and key
const UNVERIFIED = {
  'panels/fan.js::${type}.set': 'the fan and lamp rows\' switch (tagged fan.set / light.set in fanPanel) and level slider (the kit slider\'s range, no tag of its own: a verb has one tagged control); both send <type>.set',
  'panels/fan.js::${type}.get': 'the fan and lamp rows\' Read button (tagged fan.get / light.get in fanPanel, passed to the row as tags.get); it sends <type>.get',
  'calibrate/legs.js::calrun.current': 'the legs card\'s current button: its builder sends calrun.current (legs.js one sender)',
  'calibrate/legs.js::calrun.zero.apply': 'the legs card\'s zero button: its builder sends calrun.zero.apply',
  'calibrate/legs.js::calrun.trim': 'the legs card\'s trim buttons (down, up): its builder sends calrun.trim',
  'calibrate/vision.js::cal.vision.live': 'the Live switch\'s button b: each Live | Off button sends cal.vision.live (vision.js)',
  'console/rate.js::sim.timescale': 'the rate slider: its builder sends sim.timescale',
  'panels/legs.js::script': 'arrive, roundtrip: the legs panel\'s startCmd sends script (bound where built)',
  'panels/legs.js::move': 'move all: the legs panel\'s moveCmd sends move (bound where built)',
  'panels/legs.js::script.pause': 'pause: the legs panel\'s pauseCmd sends script.pause (bound where built)',
  'panels/legs.js::script.resume': 'resume: the legs panel\'s pauseCmd sends script.resume (bound where built)',
  'scriptcard.js::script': 'Run: runBtn is built by the card; its run() sends script (bound at the button)',
};
// the cmd.run sites the gate does not bind, pinned by file, enclosing function and verb (the key) with the reason
const EXEMPT = {
  'calibrate/legs.js::out::?': 'the legs card\'s one sender (out): its buttons (Set, Zero all legs, the trims) are bound where built (calibrate/legs.js bindLock)',
  'calibrate/panel.js::read::?': 'read(action): the gate asks gate.why(`cal.${action}`) on the line before the send (a template key: the guard reads literal keys only)',
  'calibrate/vision.js::onChange::cal.vision.live': 'the Live switch\'s onChange: each of its Live | Off buttons is bound (bindLock in vision.js); the switch is built before its change',
  'calibrate/vision.js::onChange::calrun.vision.follow': 'the Follow toggle\'s onChange: the toggle is bound after it is built (bindLock on follow.root)',
  'lease.js::(anon)::?': 'the lease protocol (take, release): never gated; the lease is what the gate reads',
  'script/main.js::listRuns::runs.list': 'the routines page\'s read of the catalogue (runs list): free and taken while paused (verb table), so only the link holds it; the page sends it at each hello and after a recording',
  'script/compileloop.js::fire::routines.compile': 'a compile is a read of the host\'s planner (lease free, paused ok, nothing driven): it is asked at each pause in editing, and its answer is the form\'s verdict; Save and Run are the gated commands',
  'lease.js::renew::claim': 'the lease renewal on the page\'s own clock while it drives: never gated (the lease is what the gate reads)',
  'page.js::sim::?': 'the simulated world\'s one sender (sim(action, values)): each sim control is bound or gated where it is built (pause.js, catch, disturb)',
  'panels/fan.js::ask::?': 'the Fan card\'s one sender (ask): the switch and the level slider (fan.set) and Read (fan.get) are bindLock\'d where built (panels/fan.js)',
  'panels/legs.js::attempt::?': 'legsPanel\'s one sender (attempt): arrive, roundtrip, move all, pause and resume are bound where built (panels/legs.js bindLock)',
  'power.js::act::?': 'the power card\'s one sender (act): Enable, Clear, Release and Reboot are locked in paint() from the gate (gate.why in paint)',
  'scriptcard.js::stop::stopScript': 'Stop\'s callback: stopBtn is bindLock\'d with its verb (stopScript, a stop: never locked, DV8)',
  'sync.js::askRanges::ranges': 'the sliders\' reachable-interval query, not a control (the sliders are locked by the pose)',
};
// the raw sends (a send( that is not cmd.run), pinned by file, enclosing function and callee, with the reason
const RAW_SENDS = {
  'disturb/gmodel.js::sendBuilt::send': 'a continuous hand (sim.disturb / sim.stream, sendBuilt): built by cmd.build, no per-message answer (inflight does not apply). GAP: a hand is not gated where it starts (a paused drag is refused by the host and shown)',
  'drag.js::move::send': 'a local pose pump (onDrag): not a wire send; the stream is sent by main.js (cmd.run(link.send, \'stream\'))',
  'link.js::send::line.send': 'the link\'s own transport (line.send): the wire itself',
  'move.js::go::send': 'the move panel\'s go (an injected send): main.js passes a function that calls cmd.run(link.send, \'move\')',
  'pause.js::ask::send': 'the pause control\'s ask (an injected send): main.js passes (on) => sim(\'pause\', {on}) (cmd.run in page.js sim)',
  'proto/cmd.js::run::send': 'the one wire send: cmd.run hands its built message to the caller\'s send',
  'target.js::pump::send': 'the target\'s pump: a local send of its own question (the ranges / preview query), not a command',
};

const siteKey = (file, node, verb) => `${file}::${fnName(node)}::${verb ?? '?'}`;
const rawKey = (file, node) => `${file}::${fnName(node)}::${calleeOf(node)}`;

// the literal type a cmd.run inside a node names (for a key function: its key must name that type)
const typeOfRun = (first) => {
  let type;
  const visit = (n) => {
    if (ts.isCallExpression(n) && calleeOf(n) === 'cmd.run' && type === undefined && n.arguments[1] && ts.isStringLiteral(n.arguments[1])) type = n.arguments[1].text;
    ts.forEachChild(n, visit);
  };
  visit(first);
  return type;
};

test('bindLock is called at exactly the pinned sites (per file); a site added or removed fails until BIND_SITES is updated', () => {
  const per = {};
  for (const { file } of calls('bindLock')) per[file] = (per[file] ?? 0) + 1;
  assert.deepEqual(per, BIND_SITES);
  assert.equal(Object.values(BIND_SITES).reduce((a, b) => a + b, 0), 37);
});

test('each bindLock key is the verb of the command it guards (the tag\'s verb or the cmd.run\'s), or is pinned UNVERIFIED by file and key', () => {
  const bad = [];
  for (const { file, node } of calls('bindLock')) {
    const [first, , keyArg] = node.arguments;
    if (!keyArg) { bad.push(`${file}: no key`); continue; }
    if (ts.isStringLiteral(keyArg)) {
      const verb = verbOfBound(first);
      if (verb === undefined) {
        if (UNVERIFIED[`${file}::${keyArg.text}`] === undefined) bad.push(`${file}: bindLock key '${keyArg.text}' has no verb in its node: pin it UNVERIFIED`);
      } else if (verb !== keyArg.text) bad.push(`${file}: bindLock key '${keyArg.text}' guards '${verb}'`);
    } else if (ts.isArrowFunction(keyArg)) {
      const type = typeOfRun(first);
      if (type === undefined || !keyArg.getText().includes(`${type}.`)) bad.push(`${file}: a key function must name the verb's type (${type})`);
    } else if (ts.isTemplateExpression(keyArg)) {
      // a key built from a row's type (`${type}.set`): pinned by its text, since the verb is not one literal here
      if (UNVERIFIED[`${file}::${keyArg.getText().slice(1, -1)}`] === undefined) bad.push(`${file}: bindLock key ${keyArg.getText()} has no pin: pin it UNVERIFIED`);
    } else bad.push(`${file}: bindLock key must be a literal, a template or a function`);
  }
  assert.deepEqual(bad, []);
  for (const [k, why] of Object.entries(UNVERIFIED)) assert.ok(why.length >= 40, `${k}: the reason is too short`);
});

test('every cmd.run is bound to the gate (its verb asked by its function or one around it, or a bindLock), or EXEMPT by file, function and verb', () => {
  const used = new Set();
  const stale = [];
  const unbound = [];
  for (const { file, node } of calls('cmd.run')) {
    const key = siteKey(file, node, keyOf(node));
    if (EXEMPT[key] !== undefined) { used.add(key); if (boundBy(node)) stale.push(`${key} is bound: drop its EXEMPT entry`); continue; }
    if (!boundBy(node)) unbound.push(`${key}: ${node.getText().slice(0, 90)}`);
  }
  assert.deepEqual(stale, [], 'an EXEMPT entry the gate already binds (the exemption is stale)');
  assert.deepEqual(unbound, [], 'a cmd.run the gate does not bind (bind it, or pin it in EXEMPT with its reason)');
  for (const [key, why] of Object.entries(EXEMPT)) {
    assert.ok(why.length >= 40, `${key}: the reason is too short`);
    assert.ok(used.has(key), `EXEMPT pins no cmd.run site: ${key}`);
  }
});

test('every raw send( (a call of send, not cmd.run) is pinned by file, function and callee, with its reason', () => {
  const found = [];
  for (const [file, sf] of parsed) {
    const visit = (n) => {
      if (ts.isCallExpression(n)) {
        const c = calleeOf(n);
        if (c === 'send' || (c !== null && /\.send$/.test(c))) found.push(rawKey(file, n));
      }
      ts.forEachChild(n, visit);
    };
    visit(sf);
  }
  assert.deepEqual([...new Set(found)].sort(), Object.keys(RAW_SENDS).sort(), 'the raw sends: pin each new one in RAW_SENDS (with its reason), or route it through cmd.run');
  for (const [key, why] of Object.entries(RAW_SENDS)) assert.ok(why.length >= 40, `${key}: the reason is too short`);
});

test('page.js: lock() calls the gate\'s changed() (every page change repaints the bound controls)', () => {
  const src = readFileSync(join(CONTROL, 'page.js'), 'utf8');
  const body = src.slice(src.indexOf('const lock = () => {'), src.indexOf('\n  };', src.indexOf('const lock = () => {')));
  assert.ok(/gate\.changed\(\)/.test(body), 'lock() calls gate.changed()');
});

test('start.js: the link coming back sets the page\'s link fact (the gate\'s subscriber re-locks), so a Stop is not left locked until the hello', () => {
  const src = readFileSync(join(CONTROL, 'start.js'), 'utf8');
  assert.ok(/onOpen: tell\(\(\) => \{[^}]*ui\?\.linkUp\(\)/.test(src), 'onOpen calls ui.linkUp()');
});

test('the script loop stops with the gate\'s reason, and sends no Run, while the gate holds the Run (paused)', () => {
  const facts = { up: true, paused: false, state: 'on', lead: null, readiness: null };
  const gate = createGate(() => ({ ...facts, off: facts.state !== 'on', row: rowOf }));
  const sent = [];
  const c = scriptCard((m) => sent.push(m), gate, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  c.root.querySelectorAll('input').find((i) => i.getAttribute('type') === 'checkbox').checked = true; // loop
  c.root.querySelectorAll('button').find((b) => b.getAttribute('data-verb') === 'script').dispatchEvent(new Event('click'));
  const running = { host: { script: { name: 'routine', elapsed: 1, T: 5 } } };
  confirmed(running);
  c.frame(running);
  facts.paused = true;
  c.frame({ host: { script: { name: 'routine', elapsed: 5.6, T: 5 } } }); // ended, past T + LOOP_REST: the loop would run it again
  assert.equal(sent.length, 1, 'the loop sends nothing while paused');
  assert.ok([c.root, ...c.root.querySelectorAll("*")].some((n) => n.textContent === WHY.paused), 'the reason is shown');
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
  const stop = [...card.body.flatMap((n) => [n, ...n.querySelectorAll("*")])].find((n) => n.textContent === 'E-stop');
  assert.equal(stop.getAttribute('aria-disabled'), null, 'down: still pressable (DV8)');
  up = true;
  gate.changed();
  assert.equal(stop.getAttribute('aria-disabled'), null, 'up, paused, off, led by another page: still pressable');
});

// the literal key of a gate.why('…') call (the page's gate), else null
const whyKeyOf = (a) => (ts.isCallExpression(a) && calleeOf(a) === 'gate.why' && a.arguments[0] && ts.isStringLiteral(a.arguments[0]) ? a.arguments[0].text : null);

test('every bindLock takes the page\'s gate (its second argument is the identifier gate), and openGate() is made only as a default parameter (M2)', () => {
  const bad = [];
  for (const { file, node } of calls('bindLock')) {
    const g = node.arguments[1];
    if (!g || !ts.isIdentifier(g) || g.text !== 'gate') bad.push(`${file}: bindLock takes ${g ? g.getText() : 'no gate'}, not the page's gate`);
  }
  for (const [file, sf] of parsed) {
    // the callee is resolved through the import binding: `import { openGate as og }` makes og() an openGate call, and `import * as G` makes G.openGate()
    const local = new Set(), spaces = new Set();
    for (const st of sf.statements) {
      if (!ts.isImportDeclaration(st) || !/\/gate\/gate\.js'$|^'\.\/gate\.js'$/.test(st.moduleSpecifier.getText()) || !st.importClause?.namedBindings) continue;
      const nb = st.importClause.namedBindings;
      if (ts.isNamespaceImport(nb)) spaces.add(nb.name.text);
      else for (const el of nb.elements) if ((el.propertyName ?? el.name).text === 'openGate') local.add(el.name.text);
    }
    const isOpenGateCall = (c) => ts.isIdentifier(c.expression) ? local.has(c.expression.text)
      : ts.isPropertyAccessExpression(c.expression) && ts.isIdentifier(c.expression.expression) && spaces.has(c.expression.expression.text) && c.expression.name.text === 'openGate';
    const visit = (n) => {
      const p = n.parent;
      const dflt = !!p && (ts.isParameter(p) || ts.isBindingElement(p)) && p.initializer === n; // gate = openGate() in a parameter
      if (ts.isCallExpression(n) && isOpenGateCall(n) && !dflt) bad.push(`${file}: openGate() outside a default parameter (a fresh open gate, not the page's)`);
      ts.forEachChild(n, visit);
    };
    visit(sf);
  }
  assert.deepEqual(bad, []);
});

test('main.js gives the power card its two reasons: Enable\'s (power.enable) and Release\'s (power.release: taken paused) (M11)', () => {
  const main = parsed.find(([file]) => file === 'page.js')[1];
  const found = [];
  const visit = (n) => { if (ts.isCallExpression(n) && calleeOf(n) === 'power.gate') found.push(n); ts.forEachChild(n, visit); };
  visit(main);
  assert.equal(found.length, 1, 'one power.gate call in page.js');
  assert.deepEqual(found[0].arguments.map(whyKeyOf), ['power.enable', 'power.release'], 'Enable\'s reason, then Release\'s');
});
