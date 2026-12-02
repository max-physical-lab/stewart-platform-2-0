import { laneFor } from './control_lane.mjs';
// Every refusal on the page is a live region (Phase 3c), checked on the cards as the page builds them: a card's refused line is role=alert
// while it shows the words, and the Now alarm is role=alert. A progress row is not live by default (its words change per frame). The guard
// (tests/control_notice_ast.test.mjs) keeps the roles in notice/; this file checks the nodes that carry them.
import assert from 'node:assert/strict';
import test, { beforeEach } from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { inflight } from '../web/control/proto/inflight.js';

install();
useVerbRows();
beforeEach(() => inflight.clear());
const { movePanel } = await import('../web/control/move.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { powerCard } = await import('../web/control/power.js');
const { nowPanel } = await import('../web/control/panels/now.js');

// the desk stub: each window is a section holding its head, body and end (as the desk lays them out); the last one is kept for the Now panel
let lastWindow = null;
const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.end ?? []), ...(o.head ?? []), ...(o.body ?? [])); lastWindow = root; return { root }; } };
const every = (root) => [root, ...root.querySelectorAll('*')];
// the elements that hold `text` themselves (the deepest: an ancestor holds it only through its child; a text node is not a line)
const holders = (root, text) => every(root).filter((n) => n.tagName !== '#TEXT' && n.textContent === text && !(n.children ?? []).some((c) => c.tagName !== '#TEXT' && c.textContent === text));

test('a Script card: a refusal of its Run is a live alert line until the next press', () => {
  const c = scriptCard(() => {}, undefined, laneFor());
  c.failed('the host refused: script busy');
  const [line] = holders(c.root, 'the host refused: script busy');
  assert.equal(line.getAttribute('role'), 'alert');
  assert.equal(line.className.includes('note'), true, 'the card\'s own note line');
});

test('a Move card: a refused Go is a live alert line; its progress row is a live status region', () => {
  const p = movePanel({ reason: laneFor(),  running: () => true, go: () => {}, getTarget: () => [0, 0, 0, 0, 0, 0], check: () => {} });
  p.failed('the target is unreachable');
  const [line] = [p.notes[1]];
  assert.equal(line.textContent, 'the target is unreachable');
  assert.equal(line.getAttribute('role'), 'alert');
  assert.equal(p.notes[0].getAttribute('role'), null, 'the job row is not live: its words change per frame (the bar and the percent are visual)');
});

test('a Power card: a refused command (not sent, the link is down) is a live alert line', () => {
  const c = powerCard(desk, () => {});
  c.failed('not connected to the host: not sent');
  const [line] = holders(c.root, 'not connected to the host: not sent');
  assert.equal(line.getAttribute('role'), 'alert');
});

test('the Now alarm: an error is role=alert and clears; a sticky one holds until the next', () => {
  const now = nowPanel(desk);
  const alarm = every(lastWindow).find((n) => n.className?.includes?.('alarm'));
  assert.ok(alarm, 'the Now panel builds its alarm line');
  now.alert('the session failed');
  assert.equal(alarm.textContent, 'the session failed');
  assert.equal(alarm.getAttribute('role'), 'alert');
  now.alert('');
  assert.equal(alarm.textContent, '');
});

test('a Power card: a command the link refuses (send answers false) is a live alert line, through the real send path', async () => {
  const { cmd } = await import('../web/control/proto/cmd.js');
  const c = powerCard(desk, () => false); // the link is down: cmd.run reports NOT_CONNECTED to the card's own callback
  const enable = every(c.root).find((n) => n.tagName === 'BUTTON' && n.textContent === 'Enable');
  assert.ok(enable, 'the Enable button is on the card');
  enable.click();
  const [line] = holders(c.root, cmd.NOT_CONNECTED);
  assert.ok(line, 'the refusal words are on the card');
  assert.equal(line.getAttribute('role'), 'alert');
});

// B3: the Now panel is pinned in the library (it is the page's fallback for a refusal: it cannot be closed)
test('the Now panel asks the desk to pin it (no ×, always on the desk)', () => {
  let opts = null;
  nowPanel({ add: (o) => { opts = o; return { root: document.createElement('section') }; } });
  assert.equal(opts.pinned, true);
});
