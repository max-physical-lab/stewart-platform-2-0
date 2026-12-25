// What the Move card says aloud when it is cancelled (a new hello after a restart, or another mode): `node rr/cancel_said.mjs` in the checkout.
import { laneFor } from '../tests/control_lane.mjs';
import { install } from '../tests/dom.mjs';
import { useVerbRows } from '../tests/control_rows.mjs';
import { inflight } from '../web/control/proto/inflight.js';
import { cmd } from '../web/control/proto/cmd.js';

install();
useVerbRows();
const { movePanel } = await import('../web/control/move.js');
const nap = (ms) => new Promise((r) => setTimeout(r, ms));
const PLAN = { T: 1.25, Tmin: 0.5, binding: { kind: 'speed', leg: 2 }, job: 'boot-1' };
async function run(name, steps) {
  inflight.clear();
  const p = movePanel({ reason: laneFor(), running: () => true, getTarget: () => [1, 2, 3, 0, 0, 0],
    go: (target, speed) => cmd.run(() => {}, 'move', null, { target, speed }) });
  document.body.replaceChildren(...p.tail, ...p.notes);
  await nap(200);
  const said = [], seen = new Set();
  const watch = setInterval(() => { for (const e of document.querySelectorAll('[role="status"]')) if (e.textContent && !seen.has(e.textContent)) { seen.add(e.textContent); said.push(e.textContent); } }, 5);
  p.tail[1].dispatchEvent(new Event('click'));
  await nap(150);
  await steps(p);
  await nap(300);
  clearInterval(watch);
  console.log(name.padEnd(46), JSON.stringify(said), '| on the card:', JSON.stringify(p.notes.filter((n) => !n.hidden).map((n) => n.textContent)));
}
await run('planned, moving 26 %, then cancelled', async (p) => { p.planned(PLAN); p.progress({ progress: 0.26 }, null); await nap(100); p.cancel(); });
await run('sent, not answered, then cancelled', async (p) => { p.cancel(); });
await run('control: planned, moved, arrived, then cancelled', async (p) => { p.planned(PLAN); p.progress({ progress: 0.5 }, null); p.progress(null, null); await nap(100); p.cancel(); });
await run('control: the host refused it, then cancelled', async (p) => { p.failed('Out of reach'); await nap(100); p.cancel(); });
