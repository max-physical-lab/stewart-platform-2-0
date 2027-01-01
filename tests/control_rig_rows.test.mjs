// Gate behavior for controls whose verb is absent from the connected hub’s hello.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createGate, WHY, LEASED, isAbsent } from 'hwc/control/gate/gate.js';
import { setVerbs, rowOf } from '../web/control/verbmsg.js';

const load = (f) => JSON.parse(readFileSync(new URL(f, import.meta.url), 'utf8'));
const EMU = load('./verb_rows.json');
const REAL = EMU.filter((r) => r.type !== 'sim');
const ROWS = { real: REAL, emu: EMU };
const key = (r) => (r.action ? `${r.type}.${r.action}` : r.type);
const HERE = Object.fromEntries(Object.entries(ROWS).map(([hub, rows]) => [hub, new Set(rows.map(key))]));
const UNION = [...HERE.emu];
const FACTS = { free: {}, paused: { paused: true }, leased: { lead: '#7 agent' } };
const STOPS = new Set(['power.stop', 'stopScript', 'calrun.job.stop']);

// the page's gate on one rig's rows (setVerbs is the page's hello: rowOf reads it)
function gateOn(rig, facts = {}) {
  setVerbs(ROWS[rig]);
  return createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, ...facts, row: rowOf }));
}
const splitKey = (k) => { const d = k.indexOf('.'); return d < 0 ? { type: k, action: null } : { type: k.slice(0, d), action: k.slice(d + 1) }; };


test('the words of an absent control are the page\'s: "Not available"; isAbsent names exactly them', () => {
  assert.equal(WHY.absent, 'Not available');
  assert.equal(isAbsent(WHY.absent), true);
  assert.equal(isAbsent(WHY.paused), false);
  assert.equal(isAbsent(null), false);
});

for (const rig of ['real', 'emu']) {
  for (const [label, facts] of Object.entries(FACTS)) {
    test(`${rig} page x every control x ${label}: here is open or its own reason; not here is WHY.absent (a stop is open)`, () => {
      const g = gateOn(rig, facts);
      for (const k of UNION) {
        const w = g.why(k);
        if (HERE[rig].has(k)) {
          assert.ok(!isAbsent(w), `${k} is on the ${rig} rig: ${w}`);
          if (w === null && !STOPS.has(k)) continue;
        } else if (STOPS.has(k)) {
          assert.equal(w, null, `${k}: a stop is never locked`);
        } else {
          assert.equal(w, WHY.absent, `${k} is not on the ${rig} rig`);
        }
      }
    });
  }
}

test('a key and its object form are one control: the stop check follows the name, not the spelling', () => {
  for (const rig of ['real', 'emu']) {
    for (const [label, facts] of Object.entries(FACTS)) {
      const g = gateOn(rig, facts);
      for (const k of UNION) assert.equal(g.why(splitKey(k)), g.why(k), `${rig} ${label} ${k}`);
    }
  }
  const paused = gateOn('emu', { paused: true });
  assert.equal(paused.why({ type: 'power', action: 'stop' }), null, 'a stop given as an object is never locked by the pause');
  assert.equal(paused.why('power.stop'), null);
});

test('a stop with no row on the page is still never locked; a non-stop with no row is not here', () => {
  const none = createGate(() => ({ up: true, paused: true, off: false, state: 'on', lead: '#7 agent', readiness: null, row: () => null }));
  assert.equal(none.why('stopScript'), null);
  assert.equal(none.why('power.stop'), null);
  assert.equal(none.why('drive'), WHY.absent);
  assert.notEqual(LEASED, WHY.absent);
});

test('the page shows the absent reason nowhere as a lock: the console line, the notice lines and the bound controls read isAbsent', () => {
  const src = (rel) => readFileSync(rel.startsWith('hwc/') ? `${process.env.HWC_WEB}/${rel.slice(4)}` : new URL(rel, import.meta.url), 'utf8'); // hwc's sheets (tools/node-test.sh sets HWC_WEB)
  assert.match(src('../web/control/console.js'), /why = isAbsent\(w\) \? null : w/, 'the status line takes no absent reason as a lock');
  assert.match(src('hwc/control/gate/bind.js'), /isAbsent\(/, 'a bound control is hidden where its row is not on the rig');
  assert.match(src('../web/control/page.js'), /modes: has\('mode'\) \? modeList\(first\) : \[\]/, 'no mode pills on a rig without the mode row');
});

// a notice line bound to a row this rig lacks shows no reason: the absent reason is no lock, a present one is the line (behaviour, not source)
test('a reason line bound to an absent row shows nothing; a present reason shows', async () => {
  const { bindReason } = await import('hwc/control/notice/reason.js');
  const shown = [];
  const line = { set: (w) => shown.push(w) };
  let why = WHY.absent;
  const fns = [];
  const gate = { why: () => why, on: (fn) => { fns.push(fn); return () => {}; } };
  bindReason(line, gate, ['sim.timescale']);
  assert.equal(shown.at(-1), null, 'an absent reason is no line');
  why = WHY.paused;
  fns.forEach((fn) => fn());
  assert.equal(shown.at(-1), WHY.paused, 'a present reason is the line');
});
