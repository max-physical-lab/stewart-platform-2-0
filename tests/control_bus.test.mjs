// This machine's bus registrations (web/control/plan.js BUS, page.js) and the verb lookup (status.js has). The bus itself:
// hw-console tests/control_bus.test.mjs.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const { busFrom } = await import('hwc/control/bus.js');
const { BUS } = await import('../web/control/plan.js');
const { has } = await import('../web/control/status.js');
const { setVerbs } = await import('hwc/control/verbmsg.js');

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', 'web', 'control');

test('has is the verb lookup the page uses everywhere', () => {
  const hello = { verbs: [{ type: 'power', action: 'reboot' }, { type: 'sim', action: null }, { type: 'cal', action: 'vision' }] };
  setVerbs(hello.verbs); // the rows the hello brought (the verbs step sets them on the page)
  assert.ok(has('power', 'reboot'));
  assert.ok(has('sim'));
  assert.equal(has('cal', 'status'), null);
  setVerbs([]); // no rows yet: nothing can be built
  assert.equal(has('power'), null);
});

test('the main page registers its windows on the bus (no hand fan-out)', () => {
  const src = readFileSync(join(ROOT, 'page.js'), 'utf8');
  assert.ok(!/\bhello\(m\) \{/.test(src) && !/\bframe\(f\) \{/.test(src), 'page.js keeps a hand-written hello or frame body');
  assert.equal((src.match(/bus\.add\(/g) ?? []).length, 0, 'page.js hand-registers no bus unit: window/registry.js BUS declares them');
  assert.ok(/busFrom\(BUS, steps\)/.test(src), 'page.js builds the bus from BUS and its steps');
});

// The page's registrations as web/control/main.js declared them before BUS (name, hello stage, frame stage): the order the page runs, snapshotted.
const OLD_BUS = [
  ['words', 'page', null], ['lead', 'page', null], ['modes', 'page', null], ['verbs', 'page', null],
  ['lease', 'page', 'lease'], ['power', 'page', 'power'], ['inflight', null, 'inflight'], ['pitcher', 'page', null], ['tabs', 'page', null],
  ['forget', 'page', null], ['stage', 'page', null], ['sim-windows', 'page', null], ['gate', 'gate', null], ['mode', null, 'mode'],
  ['pause', null, 'pause'], ['gate', null, 'gate'], ['refusals', null, 'refusals'], ['world', null, 'world'], ['sim-frames', null, 'sim'],
  ['kin', null, 'pose'], ['adopt', null, 'pose'], ['ball', null, 'props'], ['readouts', null, 'instruments'], ['instruments', null, 'instruments'],
];

test('the registry declares the 24 bus registrations in the page\'s old order and stages', () => {
  assert.equal(BUS.length, 24);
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
  assert.deepEqual(hellos, ['hello:words', 'hello:lead', 'hello:modes', 'hello:verbs', 'hello:lease', 'hello:power',
    'hello:pitcher', 'hello:tabs', 'hello:forget', 'hello:stage', 'hello:sim-windows', 'hello:gate']);
  assert.deepEqual(log, ['frame:power', 'frame:lease', 'frame:inflight', 'frame:mode', 'frame:pause', 'frame:gate', 'frame:refusals',
    'frame:world', 'frame:sim-frames', 'frame:kin', 'frame:adopt', 'frame:ball', 'frame:readouts', 'frame:instruments']);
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
