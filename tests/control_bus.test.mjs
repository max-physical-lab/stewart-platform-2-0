// The page's bus (web/control/bus.js, refactor C finding #5): stages run in order, a stage in registration order; the frame's stages are the
// page's order (the gate before the refusals and the adoption); hello and frame keep their own lists. The shared helpers (refactor C, #9):
// ui.js put, arming (ARM_MS) and verbmsg.js has are the only definitions on the page.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const { makeBus, busFrom, FRAME, HELLO } = await import('../web/control/bus.js');
const { BUS } = await import('../web/control/window/registry.js');
const { ARM_MS, arming, put } = await import('../web/control/ui.js');
const { has } = await import('../web/control/status.js');
const { setVerbs } = await import('../web/control/verbmsg.js');

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', 'web', 'control');

function walk(dir) {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? walk(p) : p.endsWith('.js') ? [p] : [];
  });
}

test('a frame runs its stages in order, and a stage in registration order', () => {
  const bus = makeBus(), log = [];
  bus.add('late-pose', { frame: [FRAME.pose, () => log.push('late-pose')] });
  bus.add('power', { frame: [FRAME.power, () => log.push('power')] });
  bus.add('pose-b', { frame: [FRAME.pose, () => log.push('pose-b')] });
  bus.add('ball', { frame: [FRAME.ball, () => log.push('ball')] });
  bus.frame({});
  assert.deepEqual(log, ['power', 'late-pose', 'pose-b', 'ball']);
});

test('hello and frame are two lists: a hello step never runs on a frame, and the other way round', () => {
  const bus = makeBus(), log = [];
  bus.add('h', { hello: [HELLO.page, (m) => log.push(['hello', m.k])] });
  bus.add('f', { frame: [FRAME.lease, (f) => log.push(['frame', f.k])] });
  bus.hello({ k: 1 });
  bus.frame({ k: 2 });
  assert.deepEqual(log, [['hello', 1], ['frame', 2]]);
});

test('the frame stages are the page order: power, lease, mode, pause, gate, refusals, world, sim, pose, ball, instruments', () => {
  const order = ['power', 'lease', 'mode', 'pause', 'gate', 'refusals', 'world', 'sim', 'pose', 'ball', 'instruments'];
  const stages = order.map((k) => FRAME[k]);
  assert.deepEqual(stages, [...stages].sort((a, b) => a - b));
  assert.equal(new Set(stages).size, stages.length);
  assert.ok(HELLO.page < HELLO.gate);
});

test('the gate runs before the refusals and the adoption, which read what it set', () => {
  assert.ok(FRAME.gate < FRAME.refusals && FRAME.gate < FRAME.pose);
});

test('arming: the first press arms; a second of the same thing within ARM_MS completes it; a later one arms again', () => {
  let t = 0;
  const a = arming(() => t);
  assert.equal(a.press('release'), false);
  assert.equal(a.live('release'), true);
  t = ARM_MS - 1;
  assert.equal(a.press('release'), true);
  assert.equal(a.live('release'), false);
  assert.equal(a.press('release'), false); // disarmed: this one arms
  t += ARM_MS + 1;
  assert.equal(a.press('release'), false); // late: arms again
  a.disarm();
  assert.equal(a.live('release'), false);
});

test('arming is per thing: a press of another thing arms that one instead', () => {
  let t = 0;
  const a = arming(() => t);
  a.press('release');
  assert.equal(a.press('force'), false);
  assert.equal(a.live('release'), false);
});

test('put writes a node text only when it changes', () => {
  let sets = 0;
  const node = { _t: '', set textContent(v) { sets += 1; this._t = v; }, get textContent() { return this._t; } };
  put(node, 'a');
  put(node, 'a');
  put(node, 'b');
  assert.equal(sets, 2);
});

test('has is the verb lookup the page uses everywhere', () => {
  const hello = { verbs: [{ type: 'power', action: 'reboot' }, { type: 'sim', action: null }, { type: 'cal', action: 'vision' }] };
  setVerbs(hello.verbs); // the rows the hello brought (the verbs step sets them on the page)
  assert.ok(has('power', 'reboot'));
  assert.ok(has('sim'));
  assert.equal(has('cal', 'status'), null);
  setVerbs([]); // no rows yet: nothing can be built
  assert.equal(has('power'), null);
});

test('one definition of the shared helpers on the page: no local put, no second ARM_MS, no inline verb lookup', () => {
  const files = walk(ROOT);
  const rel = (p) => p.slice(ROOT.length + 1);
  for (const p of files) {
    const src = readFileSync(p, 'utf8');
    const r = rel(p);
    if (r !== 'ui.js') assert.ok(!/const put = \(node, text\)/.test(src), `${r} defines its own put: import it from ui.js`);
    if (r !== 'ui.js') assert.ok(!/export const ARM_MS/.test(src) && !/const ARM_MS =/.test(src), `${r} defines ARM_MS: ui.js owns it`);
    if (r !== 'verbmsg.js') assert.ok(!/verbs \?\? \[\]\)\.(some|find)\(/.test(src), `${r} looks a verb up inline: use verbmsg.js has`);
  }
});

test('the main page registers its windows on the bus (no hand fan-out)', () => {
  const src = readFileSync(join(ROOT, 'page.js'), 'utf8');
  assert.ok(!/\bhello\(m\) \{/.test(src) && !/\bframe\(f\) \{/.test(src), 'page.js keeps a hand-written hello or frame body');
  assert.equal((src.match(/bus\.add\(/g) ?? []).length, 0, 'page.js hand-registers no bus unit: window/registry.js BUS declares them');
  assert.ok(/busFrom\(BUS, steps\)/.test(src), 'page.js builds the bus from BUS and its steps');
});

// The page's registrations as web/control/main.js declared them before BUS (name, hello stage, frame stage): the order the page runs, snapshotted.
const OLD_BUS = [
  ['reload', 'page', null], ['words', 'page', null], ['lead', 'page', null], ['modes', 'page', null], ['verbs', 'page', null],
  ['lease', 'page', 'lease'], ['power', 'page', 'power'], ['inflight', null, 'inflight'], ['pitcher', 'page', null], ['tabs', 'page', null],
  ['forget', 'page', null], ['stage', 'page', null], ['sim-windows', 'page', null], ['gate', 'gate', null], ['mode', null, 'mode'],
  ['pause', null, 'pause'], ['gate', null, 'gate'], ['refusals', null, 'refusals'], ['world', null, 'world'], ['sim-frames', null, 'sim'],
  ['kin', null, 'pose'], ['adopt', null, 'pose'], ['ball', null, 'ball'], ['readouts', null, 'instruments'], ['instruments', null, 'instruments'],
];

test('the registry declares the 25 bus registrations in the page\'s old order and stages', () => {
  assert.equal(BUS.length, 25);
  assert.deepEqual(BUS.map((u) => [u.name, u.hello ?? null, u.frame ?? null]), OLD_BUS);
  assert.ok(Object.isFrozen(BUS) && BUS.every((u) => Object.isFrozen(u)), 'BUS and its entries are frozen');
});

test('busFrom runs the hellos and frames in the old order (the stage, then the registration)', () => {
  const log = [], steps = {};
  for (const u of BUS) {
    const s = (steps[u.name] ??= {});
    if (u.hello) s.hello = () => log.push(`hello:${u.name}`);
    if (u.frame) s.frame = () => log.push(`frame:${u.name}`);
  }
  const bus = busFrom(BUS, steps);
  bus.hello({});
  const hellos = log.splice(0);
  bus.frame({});
  assert.deepEqual(hellos, ['hello:reload', 'hello:words', 'hello:lead', 'hello:modes', 'hello:verbs', 'hello:lease', 'hello:power',
    'hello:pitcher', 'hello:tabs', 'hello:forget', 'hello:stage', 'hello:sim-windows', 'hello:gate']);
  assert.deepEqual(log, ['frame:power', 'frame:lease', 'frame:inflight', 'frame:mode', 'frame:pause', 'frame:gate', 'frame:refusals',
    'frame:world', 'frame:sim-frames', 'frame:kin', 'frame:adopt', 'frame:ball', 'frame:readouts', 'frame:instruments']);
});

test('busFrom throws on a missing step, an undeclared step, an unknown stage, no stage, or a duplicate', () => {
  const noop = () => {};
  assert.throws(() => busFrom([{ name: 'a', hello: 'page' }], {}), /a has no hello step/);
  assert.throws(() => busFrom([{ name: 'a', hello: 'page' }], { a: { hello: noop, frame: noop } }), /a\.frame is not declared/);
  assert.throws(() => busFrom([{ name: 'a', hello: 'nope' }], { a: { hello: noop } }), /at no stage nope/);
  assert.throws(() => busFrom([{ name: 'a' }], { a: {} }), /declares no stage/);
  assert.throws(() => busFrom([{ name: 'a', hello: 'page' }], { a: { hello: noop }, b: {} }), /steps\.b is empty/, 'an empty steps entry is an error');
  assert.throws(() => busFrom([{ name: 'a', hello: 'page' }, { name: 'a', hello: 'page' }], { a: { hello: noop } }), /declared twice/);
});

test('a recording plays through the same steps: its frames go to the view steps only, and the live frames skip them meanwhile', () => {
  const log = [], steps = {};
  for (const u of BUS) {
    const s = (steps[u.name] ??= {});
    if (u.hello) s.hello = () => {};
    if (u.frame) s.frame = (f) => log.push(`${f.src}:${u.name}`);
  }
  const bus = busFrom(BUS, steps);
  const views = BUS.filter((u) => u.view).map((u) => u.name);
  assert.deepEqual(views, ['kin', 'ball', 'readouts'], 'the steps that only draw state; the live host\'s steps (power, lease, gate, sim, adopt) are not views');
  bus.play(true);
  bus.show({ src: 'rec' });
  bus.frame({ src: 'live' });
  assert.deepEqual(log.filter((x) => x.startsWith('rec')), ['rec:kin', 'rec:ball', 'rec:readouts'], 'a recording\'s frame: the view steps, in the page\'s order');
  assert.ok(!log.some((x) => x.startsWith('live') && views.includes(x.slice(5))), 'a live frame skips the view steps while a recording plays');
  assert.ok(log.includes('live:power') && log.includes('live:gate') && log.includes('live:adopt'), 'and runs the rest: the power, the gate, the lease still follow the host');
  log.length = 0;
  bus.play(false);
  bus.frame({ src: 'live' });
  assert.ok(views.every((n) => log.includes(`live:${n}`)), 'a recording over: the live frame draws again');
});
