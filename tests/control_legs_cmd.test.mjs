// The crank-level legs bench (web/control/panels/legs.js) sends each of its commands through cmd.run (web/control/proto/cmd.js), so a command it cannot build is
// refused by the page's path and a refusal shows on the card's status line; a success clears that line. web/control/bench/legs.js exports no
// test-only builder (trimMsg, currentMsg had no production caller and are gone).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { install } from './dom.mjs';
import './control_rows.mjs'; // a fresh in-flight store per test

install();
const { legsPanel } = await import('../web/control/panels/legs.js');
const { setVerbs } = await import('../web/control/verbmsg.js');
const { cmd } = await import('../web/control/proto/cmd.js');
const bench = await import('../web/control/bench/legs.js');
const ROWS = JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'));
const LIM = { thetaDeg: [-60, 60], peakMaxDegS: 20 };

// a card on a machine with `rows`, its hello given; `sent`: the messages the link got; `runs`: each cmd.run's [send, type, action, values]
function card(rows) {
  setVerbs(rows);
  const sent = [], runs = [];
  const run = cmd.run;
  cmd.run = (...a) => { runs.push(a.slice(1, 4)); return run(...a); };
  let spec = null;
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, (m) => sent.push(m));
  const all = [spec.body[0], ...spec.body[0].querySelectorAll("*")];
  panel.hello({ moveLimits: LIM });
  const button = (label) => all.find((n) => n.textContent === label);
  const say = all.find((n) => n.classList?.contains('line'));
  return { button, say, sent, runs, restore: () => { cmd.run = run; setVerbs(ROWS); } };
}

test('the bench exports no test-only builder: trimMsg and currentMsg are gone', () => {
  assert.equal(bench.trimMsg, undefined);
  assert.equal(bench.currentMsg, undefined);
});

test('every legs command goes through cmd.run: arrive, roundtrip, move all, pause, resume', () => {
  const c = card(ROWS);
  try {
    for (const label of ['arrive', 'roundtrip', 'move all', 'pause', 'resume']) c.button(label).dispatchEvent(new Event('click'));
    assert.deepEqual(c.runs.map((r) => [r[0], r[1]]), [['script', null], ['script', null], ['move', null], ['script', 'pause'], ['script', 'resume']]);
    assert.equal(c.sent.length, 5);
    assert.deepEqual(c.sent.map((m) => m.type), ['script', 'script', 'move', 'script', 'script']);
  } finally { c.restore(); }
});

test('a legs command the page cannot build shows its refusal on the card, and nothing is sent', () => {
  const c = card(ROWS.filter((r) => r.type !== 'move'));
  try {
    c.button('move all').dispatchEvent(new Event('click'));
    assert.match(c.say.textContent, /not on this machine/);
    assert.equal(c.sent.length, 0);
  } finally { c.restore(); }
});

test('a refusal stays on the line; the next command that is sent clears it', () => {
  const c = card(ROWS.filter((r) => r.type !== 'move'));
  try {
    c.button('move all').dispatchEvent(new Event('click'));
    assert.match(c.say.textContent, /not on this machine/);
    c.button('pause').dispatchEvent(new Event('click'));
    assert.equal(c.say.textContent, '', 'a sent command clears the line');
    assert.equal(c.sent.length, 1);
  } finally { c.restore(); }
});
