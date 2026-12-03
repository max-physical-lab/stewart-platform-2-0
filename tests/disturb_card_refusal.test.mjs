// A Disturb message the page builds from a value its row refuses (a NaN from a hand or a field) is said on the card's status, and nothing
// is sent: a pointer handler (gesture.js, gweight.js) or a card button (Apply, copy as command) never throws out of the click.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';

useVerbRows(); // the page's rows: a message is built from them
install();
const { disturbCard } = await import('../web/control/disturb/card.js');
const { sendBuilt } = await import('../web/control/disturb/gmodel.js');
const { TARGETS, holdMsg } = await import('../web/control/disturb/gtarget.js');
const { cmd } = await import('../web/control/proto/cmd.js');

// the card's event list appends rows with appendChild (happy-dom has none)
const fakeNode = Object.getPrototypeOf(document.createElement('div'));
fakeNode.appendChild ??= function appendChild(c) { this.append(c); return c; };

const PRESET = { shape: 'push', on: 'force', at: [0, 0, 0], dir: [1, 0, 0], rise: -0.5, hold: 3 };
const all = (roots) => roots.flatMap((n) => [n, ...n.querySelectorAll("*")]);
const said = (cfg) => all(cfg.body).some((n) => /not a finite number/.test(String(n.textContent ?? '')));

test('a hand\'s message that its row refuses goes to refused, and nothing is sent (the handler does not throw)', () => {
  const sent = [], refused = [];
  const ok = sendBuilt(() => holdMsg(TARGETS.plate, [0, 0], [NaN, 0, 0]), (m) => sent.push(m), (t) => refused.push(t));
  assert.equal(ok, false);
  assert.equal(sent.length, 0);
  assert.equal(refused.length, 1);
  assert.match(refused[0], /not a finite number/);
  assert.equal(sendBuilt(() => holdMsg(TARGETS.plate, [0, 0], [2, 0, 0]), (m) => sent.push(m), () => assert.fail('no refusal')), true);
  assert.equal(sent.length, 1);
});

test('Apply with a value the row refuses (the host top is not finite) shows it on the card status, sends nothing, and does not throw', () => {
  let cfg = null;
  const sent = [];
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, (m) => sent.push(m));
  // a top the page cannot size (Infinity): the cap's size is NaN, which the open row refuses
  card.configure({ kinds: { push: PRESET }, limits: { push: { force: Infinity } }, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  card.show('push', 100);
  const apply = all(cfg.body).find((n) => n.tagName === 'BUTTON' && n.textContent === 'Apply');
  assert.doesNotThrow(() => apply.dispatchEvent(new Event('click')));
  assert.equal(sent.length, 0, 'the refused message is not sent');
  assert.ok(said(cfg), 'the refusal is on the card status');
});

test('copy as command of a load the row refuses says it on the card status, copies nothing, and does not throw', () => {
  let cfg = null;
  const wrote = [];
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { clipboard: { writeText: (t) => { wrote.push(t); return Promise.resolve(); } } } });
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, () => {});
  card.configure({ kinds: { push: PRESET }, limits: { push: { force: 10 } }, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  card.frame({ events: [{ cmd: { kind: 'push', hold: NaN }, say: 'a push', metrics: {}, label: 'push', size: 1, unit: 'N' }], weight: null });
  const copy = all(cfg.body).find((n) => n.tagName === 'BUTTON' && n.textContent === 'copy as command');
  assert.doesNotThrow(() => copy.dispatchEvent(new Event('click')));
  assert.equal(wrote.length, 0);
  assert.ok(said(cfg), 'the refusal is on the card status');
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: undefined });
});

test('sendBuilt: a refusal is handed on and the message is not sent; a built message is sent once', () => {
  const sent = [], refusedWith = [];
  assert.equal(sendBuilt(() => { throw new RangeError('x: size is NaN, not a finite number'); }, (m) => sent.push(m), (t) => refusedWith.push(t)), false);
  assert.deepEqual(sent, []);
  assert.deepEqual(refusedWith, ['x: size is NaN, not a finite number']);
  assert.equal(sendBuilt(() => ({ type: 'sim' }), (m) => sent.push(m), () => assert.fail('no refusal')), true);
  assert.deepEqual(sent, [{ type: 'sim' }]);
});

// the static guard: a hand or the card never sends a builder's message bare (outside sendBuilt, which catches its refusal), and the
// hands' and the weight's refusal channel is the card's failed (web/control/disturb/view.js), so a refusal reaches the card's status
test('no disturb module sends a built message bare: a builder is always the argument of sendBuilt, and its refusal channel is wired', async () => {
  const { readFileSync } = await import('node:fs');
  const { fileURLToPath } = await import('node:url');
  const dir = fileURLToPath(new URL('../web/control/disturb/', import.meta.url));
  const BUILDERS = 'streamMsg|endMsg|holdMsg|loopMsg|startMsg|noiseMsg|tapMsg|weightMsg';
  for (const f of ['gesture.js', 'gweight.js', 'card.js', 'view.js']) {
    const src = readFileSync(dir + f, 'utf8');
    assert.doesNotMatch(src, new RegExp(`\\bsend\\(\\s*(${BUILDERS})\\(`), `${f}: a builder's message sent bare`);
    assert.doesNotMatch(src, new RegExp(`ctx\\.send\\(\\s*(${BUILDERS})\\(`), `${f}: a builder's message sent bare`);
  }
  const gesture = readFileSync(dir + 'gesture.js', 'utf8');
  assert.doesNotMatch(gesture, /ctx\.send\(/, 'the press sends only through hand (sendBuilt)');
  assert.match(gesture, /const \{ hand, refused \} = makeHand\(ctx\)/, 'the press sends through makeHand (ghand.js)');
  assert.match(readFileSync(dir + 'ghand.js', 'utf8'), /const hand = \(make\) => sendBuilt\(make, ctx\.send, \(msg\) => \{ refusals\+\+; ctx\.failed\(msg\); \}\)/, 'hand catches a refusal (and counts it)');
  assert.match(readFileSync(dir + 'view.js', 'utf8'), /failed: \(msg\) => failed\(msg\)/, 'the hands reach the card\'s failed');
  assert.match(readFileSync(dir + 'view.js', 'utf8'), /failed: \(msg\) => failed\(msg\) \}/, 'the weight reaches it too');
});

test('Apply while the link is down (its send answers false) says so on the card status, and does not throw', () => {
  let cfg = null;
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, () => false);
  card.configure({ kinds: { push: PRESET }, limits: { push: { force: 10 } }, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  card.show('push', 100);
  const apply = all(cfg.body).find((n) => n.tagName === 'BUTTON' && n.textContent === 'Apply');
  assert.doesNotThrow(() => apply.dispatchEvent(new Event('click')));
  assert.ok(all(cfg.body).some((n) => String(n.textContent ?? '').includes(cmd.NOT_CONNECTED)), 'the refusal is on the card status');
});

test('a refusal on the card status is stale after a new hello: configure clears it, so a restarted host shows no old error (#241)', () => {
  let cfg = null;
  const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }, () => {});
  card.configure({ kinds: { push: PRESET }, limits: {}, massMax: 1, dock: { presets: { push: 'push' } } }, null);
  card.status.set('Power is fault: Stop first', 'bad');
  assert.ok(all(cfg.body).some((n) => /Power is fault/.test(String(n.textContent ?? ''))), 'the refusal is on the card');
  card.configure({ kinds: { push: PRESET }, limits: {}, massMax: 1, dock: { presets: { push: 'push' } } }, null); // the next hello
  assert.equal(all(cfg.body).some((n) => /Power is fault/.test(String(n.textContent ?? ''))), false, 'the stale refusal is gone after the hello');
});
