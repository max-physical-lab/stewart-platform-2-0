// A Disturb message the page builds from a value its row refuses (a NaN from a hand) is said on the card's status, and nothing is sent:
// a pointer handler (gesture.js) never throws out of the click.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';

useVerbRows(); // the page's rows: a message is built from them
install();
const { disturbCard } = await import('../web/control/disturb/card.js');
const { sendBuilt } = await import('../web/control/disturb/gmodel.js');
const { TARGETS, hitMsg } = await import('../web/control/disturb/gtarget.js');

// the card's event list appends rows with appendChild (happy-dom has none)
const fakeNode = Object.getPrototypeOf(document.createElement('div'));
fakeNode.appendChild ??= function appendChild(c) { this.append(c); return c; };

const cardOn = () => { let cfg = null; const card = disturbCard({ add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } }); return { card, cfg: () => cfg }; };
const all = (roots) => roots.flatMap((n) => [n, ...n.querySelectorAll('*')]);

test('a hand\'s message that its row refuses goes to refused, and nothing is sent (the handler does not throw)', () => {
  const sent = [], refused = [];
  const ok = sendBuilt(() => hitMsg(TARGETS.plate, [0, 0], NaN, [0, 0, -1]), (m) => sent.push(m), (t) => refused.push(t));
  assert.equal(ok, false);
  assert.equal(sent.length, 0);
  assert.equal(refused.length, 1);
  assert.match(refused[0], /not a finite number/);
  assert.equal(sendBuilt(() => hitMsg(TARGETS.plate, [0, 0], 2, [0, 0, -1]), (m) => sent.push(m), () => assert.fail('no refusal')), true);
  assert.equal(sent.length, 1);
});

test('sendBuilt: a refusal is handed on and the message is not sent; a built message is sent once; a link that answers false is a refusal', () => {
  const sent = [], refusedWith = [];
  assert.equal(sendBuilt(() => { throw new RangeError('x: size is NaN, not a finite number'); }, (m) => sent.push(m), (t) => refusedWith.push(t)), false);
  assert.deepEqual(sent, []);
  assert.deepEqual(refusedWith, ['x: size is NaN, not a finite number']);
  assert.equal(sendBuilt(() => ({ type: 'sim' }), (m) => sent.push(m), () => assert.fail('no refusal')), true);
  assert.deepEqual(sent, [{ type: 'sim' }]);
  const down = [];
  assert.equal(sendBuilt(() => ({ type: 'sim' }), () => false, (t) => down.push(t)), false);
  assert.equal(down.length, 1);
});

test('a refused hand counts the failure and reports it to the card without sending', async () => {
  const { makeHand } = await import('../web/control/disturb/ghand.js');
  const errors = [];
  const { hand, refused } = makeHand({ send: () => assert.fail('unexpected send'), failed: (msg) => errors.push(msg) });
  assert.equal(refused(), 0);
  assert.equal(hand(() => { throw new RangeError('invalid size'); }), false);
  assert.equal(refused(), 1);
  assert.deepEqual(errors, ['invalid size']);
});

// the static guard: a hand never sends a builder's message bare (outside sendBuilt, which catches its refusal), and the hands'
// refusal channel is the card's failed (web/control/disturb/view.js), so a refusal reaches the card's status
test('no disturb module sends a built message bare: a builder is always the argument of sendBuilt, and its refusal channel is wired', async () => {
  const { readFileSync } = await import('node:fs');
  const { fileURLToPath } = await import('node:url');
  const dir = fileURLToPath(new URL('../web/control/disturb/', import.meta.url));
  const BUILDERS = 'streamMsg|endMsg|startMsg|hitMsg';
  for (const f of ['gesture.js', 'card.js', 'view.js']) {
    const src = readFileSync(dir + f, 'utf8');
    assert.doesNotMatch(src, new RegExp(`\\bsend\\(\\s*(${BUILDERS})\\(`), `${f}: a builder's message sent bare`);
    assert.doesNotMatch(src, new RegExp(`ctx\\.send\\(\\s*(${BUILDERS})\\(`), `${f}: a builder's message sent bare`);
  }
  const gesture = readFileSync(dir + 'gesture.js', 'utf8');
  assert.doesNotMatch(gesture, /ctx\.send\(/, 'the press sends only through hand (sendBuilt)');
  assert.match(gesture, /const \{ hand, refused \} = makeHand\(ctx\)/, 'the press sends through makeHand (ghand.js)');
  assert.match(readFileSync(dir + 'view.js', 'utf8'), /failed: \(msg\) => failed\(msg\)/, 'the hands reach the card\'s failed');
});

test('a refusal says itself on the card status; a new hello clears it, so a restarted host shows no old error (#241)', () => {
  const { card, cfg } = cardOn();
  card.configure({ sample: 0.0025, gesture: { stream: {}, hit: {}, ttl: 1 } }, null);
  card.failed('Power is fault: Stop first');
  assert.ok(all(cfg().body).some((n) => /Power is fault/.test(String(n.textContent ?? ''))), 'the refusal is on the card');
  card.configure({ sample: 0.0025, gesture: { stream: {}, hit: {}, ttl: 1 } }, null); // the next hello
  assert.equal(all(cfg().body).some((n) => /Power is fault/.test(String(n.textContent ?? ''))), false, 'the stale refusal is gone after the hello');
});
