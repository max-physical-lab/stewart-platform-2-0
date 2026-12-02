// The page's readiness routing, tested on the functions the real pages call: readinessRouter (web/control/earlyready.js, start.js),
// adoptHello and newer (modebar.js, main.js), lockModes and the gate (gate/gate.js). Balance must unlock with no reload when the
// host's push came in the boot window, and a stale session's push must not replay. The wiring of the pages to these functions is
// pinned by reading their source (a page with side effects is not imported here), as tests/control_bus.test.mjs does.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { readinessRouter } from '../web/control/earlyready.js';
import { adoptHello, lockModes, newer } from '../web/control/modebar.js';
import { createGate } from '../web/control/gate/gate.js';
import { rowOf } from '../web/control/verbmsg.js';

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

// the page's source with its comments removed (a commented-out call is not a call); a URL's "//" is kept
const code = (text) => text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:])\/\/[^\n]*/g, '$1');

test('wiring: main.js adopts the hello document (the statement, not a comment) and merges pushes with newer', () => {
  const main = code(src('../web/control/main.js'));
  assert.match(main, /modes = modeNames\(m\); ready = adoptHello\(m\); \}\]/, 'the modes hello statement adopts the document');
  assert.doesNotMatch(main, /ready = newer\(ready, m\.readiness\)/, 'a hello must not be merged with newer');
  assert.match(main, /readiness: \(r\) => \{ ready = newer\(ready, r\); lock\(\); \}/, 'a push is merged with newer');
});

test('wiring: start.js routes every push through the router, resets it on hello, and applies the kept push right after the build', () => {
  const start = code(src('../web/control/start.js'));
  assert.match(start, /onReadiness: \(r\) => readiness\.push\(r\),/, 'every push goes through the router');
  assert.match(start, /onHello: \(h\) => \{\s*hello = h;[\s\S]*?\breadiness\.hello\(\);/, 'a new session resets it, inside the onHello handler');
  assert.match(start, /ui\.hello\(hello\);\s*readiness\.built\(ui\);/, 'the kept push is applied right after the panels are built');
});

test('the pins read the code, not the comments: a commented-out wiring does not match', () => {
  const commented = code('// readiness.hello();\nconst x = 1; /* ui.hello(hello); readiness.built(ui); */');
  assert.doesNotMatch(commented, /readiness\.hello\(\)/);
  assert.doesNotMatch(commented, /readiness\.built/);
  assert.ok(code("const u = 'http://x'; // note").includes('http://x'));
});
