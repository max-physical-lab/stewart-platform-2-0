// The control page's busy controls announce their start and end once each (hwc busyAnnounce through ui.js): the take of the lease
// chip, a Run, a power press. A text update of a busy control says nothing; the page has one status region.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { inflight } from '../web/control/proto/inflight.js';
useVerbRows();

install();
const { makeLease } = await import('../web/control/lease.js');
const { busyAnnounce, isBusy } = await import('../web/control/ui.js');

const statusNodes = () => document.body.children.filter((c) => c.getAttribute('role') === 'status');
const said = () => statusNodes().map((n) => n.textContent);

test('busyAnnounce: the start is said once with its first text, updates are not, the end is said once', () => {
  const b = document.createElement('button');
  busyAnnounce(b, 'planning… 0 %', 'Run');
  busyAnnounce(b, 'planning… 40 %', 'Run');
  busyAnnounce(b, 'planning… 90 %', 'Run');
  assert.equal(statusNodes().length, 1, 'one status region on the page');
  assert.equal(said()[0], 'Run: planning… 0 %');
  busyAnnounce(b, null, 'Run');
  assert.equal(said()[0], 'Run done');
  assert.equal(isBusy(b), false);
});

test('the lease take announces its wait through the page region (the start once, the end once)', () => {
  let t = 0;
  const sent = [];
  const l = makeLease({ send: (m) => sent.push(m), clock: () => t, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
  take.dispatch('click');
  t += 10;
  take.dispatch('click'); // not the arming's second press in time: armed anew
  t += 100;
  take.dispatch('click');
  assert.deepEqual(sent.at(-1), { type: 'claim', action: 'take', who: 'playground' });
  assert.equal(said().at(-1), 'Take control: taking…');
  const before = said().length;
  take.dispatch('click'); // swallowed while busy: nothing said
  assert.equal(said().length, before);
  inflight.clear();
  l.frame({ lease: { holder: 3, who: null, ttl: 4 } });
  assert.equal(said().at(-1), 'Take control done');
});
