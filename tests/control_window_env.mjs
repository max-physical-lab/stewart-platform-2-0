// The page's environment on node, for control_window_api.mjs: tests/fake_dom.mjs plus the few members the desk, the canvas, the
// theme and the 3D app read; real three.js for the app's objects; the ghost test's six-leg rig. Imported first: the page's
// modules read the DOM and the app when they load.
import * as THREE from 'three';
import { install } from './fake_dom.mjs';

install();
// loader.js polls its stage rows on an interval: unref'd, so the poll never holds the test process open
const realSetInterval = globalThis.setInterval;
globalThis.setInterval = (...a) => realSetInterval(...a).unref();
const el = (tag) => document.createElement(tag);
document.documentElement ??= el('html');
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
// the fake DOM matches tag names; a window's body (desk.js) and the page's desk root (main.js) are found by class
const proto = Object.getPrototypeOf(el('div')), tagQuery = proto.querySelector;
proto.querySelector = function (sel) {
  if (!sel.startsWith('.')) return tagQuery.call(this, sel);
  for (const n of this.all()) if (n.className.split(/\s+/).includes(sel.slice(1))) return n;
  return null;
};
document.querySelector = (sel) => document.body.querySelector(sel);
proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, right: 100, bottom: 100, width: 100, height: 100 });
const deskRoot = el('div'); deskRoot.className = 'desk'; document.body.append(deskRoot); // main.js: document.querySelector('.desk')
// loader.js reads its #loading root when it loads: its stage rows are built there and never shown
document.getElementById = () => Object.assign(el('div'), { querySelector: () => el('i') });
const make2d = () => new Proxy({}, { get: (t, k) => (k in t ? t[k] : (t[k] = () => make2d())), set: (t, k, v) => { t[k] = v; return true; } });
const createElement = document.createElement.bind(document);
document.createElement = (tag) => { const e = createElement(tag); if (tag === 'canvas') e.getContext = () => make2d(); return e; }; // (a 2D canvas, never drawn)
globalThis.location = { search: '' };
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.MutationObserver ??= class { observe() {} disconnect() {} }; // hwc's token cache watches the theme
globalThis.getComputedStyle ??= () => ({ getPropertyValue: () => '' });
globalThis.IntersectionObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.requestAnimationFrame ??= () => 0; // a chart's frame is never run: the snapshot reads members, not pixels
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.window ??= { matchMedia: () => ({ matches: false, addEventListener() {} }), innerWidth: 1280, innerHeight: 800, addEventListener() {} };

// an object whose members are declared: any other member read throws (a name the page reads that nothing declares fails here)
export function declared(name, obj, allowed) {
  const extra = Reflect.ownKeys(obj).filter((k) => typeof k === 'string' && !allowed.includes(k));
  if (extra.length) throw new Error(`${name}: members not declared in the allowlist: ${extra.join(', ')}`);
  return new Proxy(obj, {
    get(t, k) {
      if (typeof k === 'symbol' || k === 'then') return Reflect.get(t, k);
      if (!allowed.includes(k)) throw new Error(`${name}.${k} is read by the page but not declared (window API allowlist)`);
      return Reflect.get(t, k);
    },
  });
}

// the 3D app's objects (three.js) and the app itself: what build() reads from the app
export function makeApp(rig) {
  const canvas = el('canvas'); canvas.parentElement = el('div');
  const stage = declared('app.v.stage', { watchTheme() {}, shadowStale: () => false, version: 0 }, ['watchTheme', 'shadowStale', 'version']);
  const v = declared('app.v', { THREE, scene: new THREE.Scene(), camera: new THREE.PerspectiveCamera(40, 4 / 3, 1, 5000),
    renderer: { domElement: canvas, render() {} }, target: new THREE.Vector3(), view() {}, render() {}, flush() {}, addPass() {},
    later() {}, moved() {}, simplifier: null, stage }, // simplifier: null, as offline (ghost.js draws the geometry as built)
  ['THREE', 'scene', 'camera', 'renderer', 'target', 'view', 'render', 'flush', 'addPass', 'later', 'moved', 'simplifier', 'stage']);
  const parts = new Map([...rig.platform.ids, ...rig.legs.flatMap((g) => Object.values(g.bodies).map((ids) => ids[0]))]
    .map((id) => [id, { geometry: new THREE.BoxGeometry(1, 1, 1) }]));
  return declared('app', { v, rig, parts: { byId: parts }, catalog: { parts: [] }, collision: { report: () => new Promise(() => {}) },
    kin: { place() {} } }, ['v', 'rig', 'parts', 'catalog', 'collision', 'kin']);
}

// the six-leg synthetic rig of tests/control_ghost.test.mjs (its bodies, joints and mounts)
const I = { R: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], t: [0, 0, 0] };
const BODIES = ['crank', 'crank_yoke', 'rod', 'rod_yoke', 'fork', 'mount'];
export const RIG = {
  frame: ['f'], bodies: BODIES, platform: { ids: ['p'], center: [0, 0, 100], home: I },
  legs: [0, 1, 2, 3, 4, 5].map((i) => ({
    joints: BODIES.map((b, k) => ({ point: [10 * i, k, 0], dir: [k % 2, 1 - (k % 2), 0] })),
    bodies: Object.fromEntries(BODIES.map((b) => [b, [`l${i}${b}`]])), mount: I })),
  camera: { resolution: [640, 480], fov_v_deg: 40, position: [0, 0, 300], up: [0, 1, 0], right: [1, 0, 0], dir: [0, 0, -1] },
};

export const HOME = [0, 0, 30, 0, 0, 0];
export const FIRST = { home: HOME, space: [[-125, -120, -50, -44, -39, -57], [123, 134, 91, 33, 40, 56]], rpmMax: 300, torqueShare: 1,
  ratio: 16, modes: [], verbs: [], readiness: {} };
export const LINK = { send() {}, up: () => true, sim() {} };
export { THREE };
