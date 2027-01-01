import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
// This machine's words on the Machine window's Enable (power/rig.js): the plate moves. The busy states are tested in hw-console.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, POWER_RIG } from './control_rows.mjs';

install();
useVerbRows();
const { powerCard } = await import('hwc/control/power.js');

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const byVerb = (root, v) => root.querySelectorAll('button').find((b) => b.getAttribute('data-verb') === v);
const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
const live = (state, can) => ({ host: { power: P(state) }, power_can: can });
const ALLOW = { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: { legs: [2] } };

test('Enable says that the plate moves: its title before the press, the card\'s line while the drives come on', () => {
  const c = powerCard(desk, () => {}, { ...POWER_RIG, clock: () => 0, later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'enable' }] });
  c.frame(live('off', ALLOW));
  assert.match(byVerb(c.root, 'power.enable').title, /the plate first moves about 3 mm and back/);
  assert.doesNotMatch(c.root.textContent, /plate moves/);
  c.frame(live('enabling', { ...ALLOW, enable: 'state_not_allowed' }));
  assert.match(c.root.textContent, /Checking the legs: the plate moves about 3 mm/);
  for (const state of ['on', 'clearing', 'booting']) { // nothing is checked there, and the plate stands still
    c.frame(live(state, { ...ALLOW, enable: 'state_not_allowed' }));
    assert.doesNotMatch(c.root.textContent, /Checking/, state);
  }
});
