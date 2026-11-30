// The Power card from the host's rules (web/control/power.js; frame.power_can, host/powerrules.py): what may run is the
// host's code, its words hello.powerWords; Release takes two presses within ARM_MS; Force… shows only for a code of
// hello.powerForceable (the host's release guard, host/powerrules.py RELEASE_GUARD) and
// sends force with hand_on_plate behind the checkbox and two presses; E-stop is never disabled; Reboot a leg per can.reboot.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { ARM_MS, powerCard } = await import('../web/control/power.js');
const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
const ON = { enable: 'already_on', release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' };
// powerForceable as host/hostframe.py identity sends it (tests/test_page_contract.py pins it to RELEASE_GUARD)
const FORCEABLE = ['pose_unknown', 'qok_bad', 'reads_none', 'reads_stale', 'tilted'];
const HELLO = { powerWords: { already_on: 'the drives are on', tilted: 'the platform is tilted past 3°: it would fall' },
  powerForceable: FORCEABLE, verbs: [{ type: 'power', action: 'reboot' }] };

function card() {
  let t = 0;
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => t, later: () => 0 });
  c.hello(HELLO);
  return { c, sent, tick: (ms) => { t += ms; } };
}

test('what may run is the host\'s: a code disables its button and titles it with the host\'s words', () => {
  const { c } = card();
  c.frame(P('on'), ON);
  assert.equal(byLabel(c.root, 'Enable').disabled, true);
  assert.equal(byLabel(c.root, 'Enable').title, 'the drives are on');
  assert.equal(byLabel(c.root, 'Release').disabled, false);
  c.frame(P('fault'), { ...ON, clear: null });
  assert.equal(byLabel(c.root, 'Clear').hidden, false, 'a clear the host would take: Clear in Enable\'s place');
  assert.equal(byLabel(c.root, 'Enable').hidden, true);
});

test('Release: the first press arms, a second within ARM_MS sends once; a late second arms again', () => {
  const { c, sent, tick } = card();
  c.frame(P('on'), ON);
  const rel = byLabel(c.root, 'Release');
  rel.dispatch('click');
  assert.deepEqual(sent, []);
  assert.equal(rel.textContent, 'Confirm release');
  tick(ARM_MS + 1);
  rel.dispatch('click');
  assert.deepEqual(sent, []);
  tick(200);
  rel.dispatch('click');
  assert.deepEqual(sent, [{ type: 'power', action: 'release' }]);
  assert.equal(rel.textContent, 'Release');
});

test('Force… follows the host\'s hello.powerForceable: reads_none offers it; a code the hello does not list does not', () => {
  const { c } = card();
  const force = byLabel(c.root, 'Force…');
  c.frame(P('on'), { ...ON, release: 'reads_none' });
  assert.equal(force.hidden, false, 'the encoders give no pose yet: the host says force it with a hand on the plate');
  c.hello({ ...HELLO, powerForceable: ['tilted'] });
  c.frame(P('on'), { ...ON, release: 'reads_stale' });
  assert.equal(force.hidden, true, 'no page-side list: only the host\'s codes');
  c.frame(P('on'), { ...ON, release: 'tilted' });
  assert.equal(force.hidden, false);
  c.hello({ powerWords: {} }); // an older host without the key: nothing is forceable
  c.frame(P('on'), { ...ON, release: 'reads_none' });
  assert.equal(force.hidden, true);
});

test('Force… only for a guard code; it needs the hand checkbox and two presses, and sends force with hand_on_plate', () => {
  const { c, sent } = card();
  const force = byLabel(c.root, 'Force…');
  for (const code of ['off', 'not_on', null]) { c.frame(P('on'), { ...ON, release: code }); assert.equal(force.hidden, true, String(code)); }
  for (const code of FORCEABLE) { c.frame(P('on'), { ...ON, release: code }); assert.equal(force.hidden, false, code); }
  c.frame(P('on'), { ...ON, release: 'tilted' });
  assert.equal(byLabel(c.root, 'Release').title, 'the platform is tilted past 3°: it would fall');
  force.dispatch('click');
  const go = byLabel(c.root, 'Force release'), box = c.root.querySelectorAll('input').find((i) => i.attrs.type === 'checkbox');
  assert.equal(go.disabled, true, 'not before the hand is on the plate');
  box.checked = true;
  box.dispatch('change');
  assert.equal(go.disabled, false);
  go.dispatch('click');
  assert.deepEqual(sent, []);
  byLabel(c.root, 'Confirm force').dispatch('click');
  assert.deepEqual(sent, [{ type: 'power', action: 'release', force: true, hand_on_plate: true }]);
});

test('E-stop is never disabled: no frame, any state, any code, any gate', () => {
  const { c, sent } = card();
  const stop = byLabel(c.root, 'E-stop');
  assert.ok(!stop.disabled);
  c.frame(P('off'), { ...ON, stop: 'not_on' });
  c.gate('Not connected to the host', 'Not connected to the host');
  assert.ok(!stop.disabled);
  stop.dispatch('click');
  assert.deepEqual(sent, [{ type: 'power', action: 'stop' }]);
});

test('Reboot: one row per leg the host says may reboot, only on a hub that has the verb', () => {
  const { c, sent } = card();
  c.frame(P('fault'), { ...ON, reboot: { legs: [2, 4] } });
  assert.deepEqual(c.root.querySelectorAll('button').filter((b) => b.textContent.startsWith('Reboot')).map((b) => b.textContent), ['Reboot L2', 'Reboot L4']);
  byLabel(c.root, 'Reboot L4').dispatch('click');
  assert.deepEqual(sent, [{ type: 'power', action: 'reboot', leg: 4 }]);
  c.hello({ ...HELLO, verbs: [] });
  c.frame(P('fault'), { ...ON, reboot: { legs: [1] } });
  assert.equal(byLabel(c.root, 'Reboot L1'), undefined, 'the sim has no reboot');
});

test('the page\'s power, lease and script messages are the ones tests/test_playground_emu.py sends the emulated hub', async () => {
  const { readFileSync } = await import('node:fs');
  const { steps } = JSON.parse(readFileSync(new URL('./fixtures/playground_msgs.json', import.meta.url), 'utf8'));
  const want = (pred) => steps.map((s) => s.msg).filter(pred);
  const { c, sent, tick } = card();
  c.frame(P('off'), { ...ON, enable: null });
  byLabel(c.root, 'Enable').dispatch('click');
  byLabel(c.root, 'E-stop').dispatch('click');
  byLabel(c.root, 'Release').dispatch('click'); tick(100); byLabel(c.root, 'Confirm release').dispatch('click');
  assert.deepEqual(sent, want((m) => m.type === 'power'));
  const { makeLease } = await import('../web/control/lease.js');
  const claims = [];
  const l = makeLease({ send: (m) => claims.push(m), visible: () => true, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  l.frame({ lease: { holder: 3, who: 'playground', ttl: 5 } });
  assert.deepEqual(claims, want((m) => m.type === 'claim'));
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const s = [], sc = scriptCard((m) => s.push(m));
  sc.configure({ sway: 'sways' });
  byLabel(sc.root, 'Stop').dispatch('click');
  assert.deepEqual(s, want((m) => m.type === 'stopScript'));
});
