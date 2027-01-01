// The control page's busy controls announce their start and end once each (hwc busyAnnounce through ui.js): the start says the first
// text, updates say nothing, the end says its outcome. The page has one status region; its messages are written in later tasks (a FIFO).
import assert from 'node:assert/strict';
import test, { beforeEach, mock } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { inflight } from 'hwc/control/proto/inflight.js';
useVerbRows();

install();
const { makeLease } = await import('hwc/control/lease.js');
const { busyAnnounce } = await import('hwc/control/ui.js');
beforeEach(() => inflight.clear());

const region = () => document.body.children.find((c) => c.getAttribute('role') === 'status');
// the page timers run on node's mocked clock (the busy announce writes each message in a later task): a tick runs them, no wall time
mock.timers.enable({ apis: ['setTimeout'] });
/** the region's text settles on `want` (each message is written in a later task) */
function said(want, ticks = 200) {
  for (let i = 0; (region()?.textContent ?? '') !== want; i++) {
    if (i >= ticks) assert.fail(`the region says "${region()?.textContent ?? ''}", not "${want}"`);
    mock.timers.tick(3);
  }
}

test('busyAnnounce: the start is said once with its first text, updates are not, the end is said once', async () => {
  const b = document.createElement('button');
  document.body.append(b);
  busyAnnounce(b, 'planning… 0 %', 'Run');
  busyAnnounce(b, 'planning… 40 %', 'Run');
  busyAnnounce(b, 'planning… 90 %', 'Run');
  said('Run: planning… 0 %');
  assert.equal(document.body.children.filter((c) => c.getAttribute('role') === 'status').length, 1, 'one status region on the page');
  busyAnnounce(b, null, 'Run');
  said('Run done');
  assert.equal(b.getAttribute('aria-busy'), null);
});

test('the lease take announces its wait through the page region: the start once, the end once (shown)', async () => {
  let t = 0;
  const l = makeLease({ who: 'playground', send: () => {}, clock: () => t, every: () => 0 });
  document.body.append(l.root);
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
  take.dispatchEvent(new Event('click'));
  t += 100;
  take.dispatchEvent(new Event('click'));
  said('Take control: Taking…');
  const before = region().textContent;
  take.dispatchEvent(new Event('click')); // swallowed while busy: nothing said
  mock.timers.tick(200);
  assert.equal(region().textContent, before, 'a press while the take waits says nothing');
  const mine = { lease: { holder: 3, who: null, ttl: 4 } };
  l.frame(confirmed(mine));
  said('Take control done');
});
