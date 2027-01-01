// The control page's line to the host (web/control/link.js), the two directions the silence/redial tests
// (control_link.test.mjs) leave: every message of the host reaches its handler (a throw and a preview hand on
// the throw itself), and what the page sends goes out on a line that is up, is refused to the sender when not.
import assert from 'node:assert/strict';
import test, { mock } from 'node:test';
import { cmd } from 'hwc/control/proto/cmd.js';
import { inflight } from 'hwc/control/proto/inflight.js';
import { useVerbRows, VERB_ROWS } from './control_rows.mjs';
import { setVerbs } from 'hwc/control/verbmsg.js';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows();
import { FakeSocket, sockets } from './control_fakes.mjs';

globalThis.WebSocket = FakeSocket;
globalThis.location = { protocol: 'http:', host: 'twin' };
globalThis.document = { hidden: true, addEventListener() {} }; // hidden: no playout, every message as it comes
globalThis.requestAnimationFrame = () => 0;
const { makeLink } = await import('hwc/control/link.js');

// a dialled line whose handlers log [name, message] into got; its watchdog interval on mock timers
function dial() {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const got = [];
  const on = (name) => (m) => got.push([name, m]);
  const link = makeLink({ onHello: on('hello'), onFrame: on('frame'), onPlan: on('plan'), onRanges: on('ranges'),
    onRefused: on('refused'), onError: on('error'), onDown: on('down'), onOpen: on('open'), onWarming: on('warming'),
    onThrow: on('throw'), onPreview: on('preview') });
  return { link, sock: sockets.at(-1), got };
}

test('the public Stop waits for its matching board success on the real link dispatch', () => {
  try {
    const { link, sock } = dial();
    sock.open();
    assert.equal(cmd.run(link.send, 'power', 'stop'), true);
    const ask = sock.sent.at(-1).ask;
    assert.equal(inflight.get('power.stop').state, 'asking');
    for (const m of [
      { type: 'power', action: 'stop', ok: true, ask: ask + 1 },
      { type: 'power', action: 'stop', ok: true },
      { type: 'power', action: 'stop', ok: false, ask },
      { type: 'power', action: 'enable', ok: true, ask },
    ]) {
      sock.say(m);
      assert.equal(inflight.get('power.stop').state, 'asking');
    }
    sock.say({ type: 'power', action: 'stop', to: 3, ok: true, ask, data: {} });
    assert.equal(inflight.get('power.stop').state, 'shown');
  } finally {
    inflight.drop('power.stop');
    mock.timers.reset();
  }
});

test('each message of the host reaches its handler; a throw and a preview hand on the throw itself', () => {
  try {
    const { sock, got } = dial();
    sock.open();
    for (const m of [{ type: 'hello', you: 3 }, { type: 'warming', percent: 10 }, { type: 'frame', host: {}, sim: {} },
      { type: 'planned', T: 1 }, { type: 'ranges' }, { type: 'refused', re: 'move', message: 'no' },
      { type: 'error', message: 'e' }, { type: 'throw', throw: { id: 1 } }, { type: 'preview', throw: { id: 2 } }]) sock.say(m);
    assert.deepEqual(got.map((g) => g[0]),
      ['open', 'hello', 'warming', 'frame', 'plan', 'ranges', 'refused', 'error', 'throw', 'preview']);
    const n = got.length;
    sock.say({ type: 'power', action: 'motor', ok: true, data: { on: false } });
    sock.say({ type: 'power', action: 'motor', ok: true, data: { on: false, unsaved: 'motor off was not saved' } });
    assert.deepEqual(got.splice(n), [['error', { message: 'motor off was not saved', record: true }]]); // the saved one says nothing
    assert.deepEqual(got.at(-2)[1], { id: 1 });
    assert.deepEqual(got.at(-1)[1], { id: 2 });
    assert.deepEqual(got.find((g) => g[0] === 'plan')[1], { type: 'planned', T: 1 });
  } finally {
    mock.timers.reset();
  }
});

test('send goes out on a line that is up; down, it is refused to the page that sent it, not queued', () => {
  try {
    const { link, sock, got } = dial();
    assert.equal(link.up(), false);
    link.send({ type: 'mode', mode: 'move' }); // dialled, not open yet
    assert.deepEqual(got, [['refused', { re: 'mode', widget: 'bar.modes', code: 'not_connected', message: 'Not connected' }]]);
    sock.open();
    assert.equal(link.up(), true);
    link.send({ type: 'mode', mode: 'move' });
    cmd.run(link.send, 'sim', 'disturb', { kind: 'tap' });
    assert.deepEqual(sock.sent.map(noAsk), [{ type: 'mode', mode: 'move' }, { type: 'sim', action: 'disturb', kind: 'tap' }]);
    sock.onclose(); // the host went away
    assert.equal(link.up(), false);
    link.send({ type: 'stream', target: [0, 0, 0, 0, 0, 0] });
    assert.equal(sock.sent.length, 2);
    assert.deepEqual(got.at(-1), ['refused', { re: 'stream', widget: 'target.sliders', code: 'not_connected', message: 'Not connected' }]);
  } finally {
    mock.timers.reset();
  }
});

// bug (b): a refusal of a command sent while the line is down carries the row's action and widget, so it lands on the card the operator
// pressed (refusals.js route): sim.pause → the Pause badge, sim.timescale → the rate, sim.disturb → the disturbance card, script → the script card
test('a command refused while down routes to its own card (action and widget from its verb row)', async () => {
  const { setVerbs } = await import('hwc/control/verbmsg.js');
  const { ownerIndex, routeIn } = await import('hwc/control/window/defineWindow.js');
  const { WINDOWS } = await import('../web/control/plan.js');
  const route = (re, action, widget) => routeIn(ownerIndex(WINDOWS), re, action, widget); // the page's routing (refusals.js, over WINDOWS)
  setVerbs([
    { type: 'sim', action: 'pause', widget: 'bar.pause', args: { 'on': 'bool' } },
    { type: 'sim', action: 'timescale', widget: 'bar.rate', args: { k: 'num' } },
    { type: 'sim', action: 'disturb', widget: 'disturb.add', args: { kind: 'str' } },
    { type: 'script', widget: 'script.run', args: { 'name?': 'str' } },
  ]);
  try {
    const { link, sock, got } = dial();
    cmd.run(link.send, 'sim', 'pause', { on: true });
    cmd.run(link.send, 'sim', 'timescale', { k: 2 });
    cmd.run(link.send, 'sim', 'disturb', { kind: 'tap' });
    link.send({ type: 'script', name: 'sway' });
    const refused = got.map((g) => g[1]);
    assert.deepEqual(refused.map((r) => [r.re, r.action, r.widget]), [
      ['sim', 'pause', 'bar.pause'], ['sim', 'timescale', 'bar.rate'], ['sim', 'disturb', 'disturb.add'], ['script', undefined, 'script.run']]);
    assert.deepEqual(refused.map((r) => route(r.re, r.action, r.widget)), ['console', 'console', 'disturb', 'target']);
    assert.equal(sock.sent.length, 0);
  } finally {
    setVerbs([]);
    mock.timers.reset();
  }
});

// one reporter: a command cmd.run sends is refused once, to the caller's own handler (the card the press came from) or else the page's
// sink, never also to the link's onRefused; a send made without cmd.run is still reported by the link
test('an offline press is refused once, on the card it came from; the link does not report it too', () => {
  setVerbs(VERB_ROWS);
  try {
    const { link, got } = dial();
    const card = [];
    assert.equal(cmd.run(link.send, 'sim', 'pause', { on: true }, (r) => card.push(r)), false);
    assert.equal(card.length, 1, 'the card the press came from hears the refusal once');
    assert.equal(card[0].message, cmd.NOT_CONNECTED);
    assert.deepEqual(got.filter((g) => g[0] === 'refused'), [], 'the link reports nothing for a command cmd.run sent');
    link.send({ type: 'mode', mode: 'move' }); // a send made without cmd.run: the link reports it, as before
    assert.equal(got.filter((g) => g[0] === 'refused').length, 1);
  } finally {
    mock.timers.reset();
  }
});

test('an offline press with no card handler goes to the page sink once, and the link not at all', () => {
  setVerbs(VERB_ROWS);
  const sunk = [];
  cmd.setRefusalSink((r) => sunk.push(r));
  try {
    const { link, got } = dial();
    cmd.run(link.send, 'sim', 'pause', { on: true });
    assert.equal(sunk.length, 1, 'the page sink hears it once');
    assert.deepEqual(got.filter((g) => g[0] === 'refused'), []);
  } finally {
    cmd.setRefusalSink(null);
    mock.timers.reset();
  }
});
