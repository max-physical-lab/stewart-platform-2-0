// The control page's windows, each built the way web/control/main.js build() builds it, on tests/fake_dom.mjs with stubs for the
// desk, the app (the three.js view), the link's send and the hello. control_window_api.test.mjs reads what each returns (its members);
// the snapshot there is the current, ad hoc surface that Phase 4's defineWindow contract will replace and be diffed against.
import { install } from './fake_dom.mjs';
import { HOME, EXTENT } from './control_pose_fixture.mjs';

install();
document.documentElement ??= document.createElement('html');
const makeEl = document.createElement.bind(document);
document.createElement = (tag) => { const e = makeEl(tag); if (tag === 'canvas') e.getContext = () => deep2(); return e; }; // (a 2D canvas, never drawn)
const deep2 = () => new Proxy({}, { get: (t, k) => (k in t ? t[k] : (t[k] = () => deep2())), set: (t, k, v) => { t[k] = v; return true; } });
document.addEventListener ??= () => {}; document.removeEventListener ??= () => {}; // (global listeners: a press outside a menu; never fired here)
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };  // (hwc's token cache watches the theme)
globalThis.getComputedStyle ??= () => ({ getPropertyValue: () => '' });
globalThis.IntersectionObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.requestAnimationFrame ??= () => 0; // (a chart's frame is never run: the snapshot reads members, not pixels)
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.window ??= { matchMedia: () => ({ matches: false, addEventListener() {} }), innerWidth: 1280, innerHeight: 800, addEventListener() {} };

const { powerCard } = await import('../web/control/power.js');
const { legsPanel } = await import('../web/control/panels/legs.js');
const { movePanel } = await import('../web/control/move.js');
const { posePanel } = await import('../web/control/pose.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { inspectPanel } = await import('../web/control/inspect.js');
const { makeCatch } = await import('../web/control/catch/view.js');
const { makeDisturb } = await import('../web/control/disturb/view.js');
const { shadowTwin } = await import('../web/control/compare/shadow.js');
const { calibratePanel } = await import('../web/control/calibrate/panel.js');
const { nowPanel } = await import('../web/control/panels/now.js');
const { instrumentsPanel } = await import('../web/control/panels/instruments.js');
const { timelinePanel } = await import('../web/control/panels/timeline.js');
const { trackingPanel, drivesPanel } = await import('../web/control/panels/drives.js');
const { cameraPanel } = await import('../web/control/panels/camera.js');
const { makeLease } = await import('../web/control/lease.js');
const { machinePill } = await import('../web/control/machinepill.js');
const { makeConsole } = await import('../web/control/console.js');
const { pauseControl } = await import('../web/control/pause.js');
const { modeSwitch } = await import('../web/control/modeswitch.js');
const { poseControl } = await import('../web/control/posecontrol.js');
const { palette } = await import('../web/control/palette.js');
const { library, libraryMenu } = await import('../web/control/library.js');
const { makeDesk } = await import('../web/control/win/desk.js');
const { makeFeed } = await import('../web/control/chart/timechart.js');
const { makeBall } = await import('../web/shared/ball.js');

// A deep stub: any member is callable and returns itself; `then` is absent so it is never awaited.
// (writes are kept: a function's own name is read-only, and a builder sets one on what it is given)
const deep = () => {
  const kept = new Map();
  const p = new Proxy(function () {}, { get: (_t, k) => (kept.has(k) ? kept.get(k) : k === 'then' ? undefined : k === Symbol.toPrimitive ? () => 0 : p),
    set: (_t, k, v) => { kept.set(k, v); return true; }, apply: () => p, construct: () => p });
  return p;
};
// A window the desk hands out: its root is a real (fake) element; every other member is a stub.
const win = (o = {}) => {
  const root = document.createElement('section'), body = document.createElement('div');
  body.className = 'body'; // the window's body, where a card mounts (as desk.js's window has it)
  root.append(body);
  root.querySelector = (sel) => (sel === '.body' ? body : null); // (the fake DOM matches tag names only)
  return new Proxy({ root, id: o.id, body: o.body }, { get: (t, k) => (k in t ? t[k] : deep()) });
};
const desk = () => ({ add: (o) => win(o), reset() {}, ready() {}, tabs: deep() });
const noop = () => {};
const FIRST = { home: HOME, space: EXTENT, rpmMax: 300, torqueShare: 1, ratio: 16, modes: [], verbs: [], readiness: {} };

// Every factory the page builds, in main.js build()'s order. Returns { name: returned object } plus the instances the rest need.
export function buildWindows() {
  const d = desk(), send = noop, feed = makeFeed();
  const app = deep(); app.catalog = { parts: [] }; app.collision = { report: () => new Promise(() => {}) }; // (a check never answers here) app.rig = { legs: [], platform: { center: [0, 0, 0] }, camera: { resolution: [640, 480], fov_v_deg: 40, position: [0, 0, 300], up: [0, 1, 0], right: [1, 0, 0], dir: [0, 0, -1] } }; // what the factories read at build
  const out = {};
  const put = (name, obj) => { out[name] = obj; return obj; };

  const now = put('nowPanel', nowPanel(d));
  put('powerCard', powerCard(d, send));
  put('legsPanel', legsPanel(d, send));
  const move = put('movePanel', movePanel({ running: () => true, go: noop, getTarget: () => HOME, check: () => ({ ok: true }), decided: () => true }));
  const pose = put('posePanel', posePanel({ home: HOME, extent: EXTENT, host: () => new Promise(() => {}), show: noop, onPose: noop,
    stream: () => true, onDecided: noop, onSettle: noop, onAsk: noop, tail: move.tail, after: move.notes }));
  const inspect = put('inspectPanel', inspectPanel(app, pose.pose, { onResult: noop, focus: noop, onShow: noop }));
  const script = put('scriptCard', scriptCard(send));
  const sw = put('modeSwitch', modeSwitch({ modes: [['idle', 'Hold', 'hold', 'Hold'], ['stream', 'Stream', 'joystick', 'Streaming'], ['move', 'Move', 'joystick', 'Position'],
    ['script', 'Script', 'menu', 'Auto'], ['balance', 'Balance', 'auto', 'Auto']], onMode: noop }));
  put('poseControl', poseControl(d, { sw, pose, script }));
  const catcher = put('makeCatch', makeCatch(app, { sim: null, desk: d, feed }));
  put('makeDisturb', makeDisturb(app, { send, desk: d, feed, controls: deep(), router: deep(), onLoads: noop }));
  const shadow = put('shadowTwin', shadowTwin(app, d, { send, feed, twin: null }));
  put('calibratePanel', calibratePanel(d, { send }));
  const dl = library(d);
  put('libraryMenu', libraryMenu(dl));
  put('palette', palette({ verbs: () => [] }));
  const disturbs = out.makeDisturb;
  put('instrumentsPanel', instrumentsPanel(dl, app, feed, FIRST, { now, disturbs, catcher, shadow }));
  put('timelinePanel', timelinePanel(dl, feed));
  put('trackingPanel', trackingPanel(dl, feed));
  put('drivesPanel', drivesPanel(dl, feed, { rpmMax: 300, torqueShare: 1 }));
  put('cameraPanel', cameraPanel(dl, app));
  const lease = put('makeLease', makeLease({ send, up: () => true }));
  const pill = put('machinePill', machinePill());
  const pause = put('pauseControl', pauseControl(send, { busy: () => false, up: () => true }));
  put('makeConsole', makeConsole({ onGhost: noop, onRate: noop, feed, onReset: noop, show: inspect.showControls, pause: pause.button, machine: pill,
    lease: lease.root, tabs: dl.phone, palette: null, onEndLoads: noop }));
  put('makeBall', makeBall({ THREE: deep(), scene: deep() }, { platform: { center: [0, 0, 0] }, legs: [] }, 0));
  put('makeDesk', makeDesk({ plan: { left: [], right: [], bottom: [], fill: null, sizes: {}, min: {}, shrink: {}, safety: {}, strip: [], narrow: {} },
    key: 'test.window-api', obstacles: () => [], band: () => [] }));
  return out;
}
