// The DOM every node test of the control page runs on: happy-dom (the engine hwc's kit tests use), installed as the page's
// globals. install() makes a fresh window, so each test file starts with an empty body. LISTENED records every event type a
// listener is registered for, in order (window, document and elements; control_window_env.mjs pins the set).
//
// Deviations from a browser, all deliberate and all here: (1) querySelectorAll and children return arrays, so Array methods work;
// (2) they are snapshots: a live NodeList/HTMLCollection in a browser updates after a mutation, these do not, so a test that holds
// one across a mutation reads the old list; (3) a listener's exception is not swallowed: errorCapture is disabled, so
// dispatchEvent throws it as a browser's own call would (happy-dom's default reports it and returns); (4) a range value is
// sanitized and a hidden or disabled node is not focused (happy-dom does neither). Nothing else about the DOM is changed.
import { Window } from 'happy-dom';

export const LISTENED = [];
const LISTENERS = new WeakMap();
// the listeners a node has for one event type, in order (a test drives them with its own event object)
export const listeners = (node, type) => [...(LISTENERS.get(node)?.[type] ?? [])]; // a copy: a browser runs the listeners it had at dispatch

// the globals a page's modules read at load time; timers and rAF stay node's (a frame loop is stubbed where a test needs it)
const GLOBALS = ['window', 'document', 'Node', 'Element', 'HTMLElement', 'Text', 'DocumentFragment', 'Event', 'CustomEvent',
  'KeyboardEvent', 'MouseEvent', 'PointerEvent', 'DOMParser', 'SVGElement', 'HTMLCanvasElement', 'HTMLInputElement',
  'HTMLSelectElement', 'HTMLButtonElement', 'getComputedStyle'];

// the one listener record: wraps the addEventListener nodes inherit (once per prototype; the window's own EventTarget class is
// not the one nodes inherit, so the chain is walked from an element)
const PATCHED = Symbol("listeners recorded");
function patchListeners(win) {
  let base = Object.getPrototypeOf(win.document.createElement("div"));
  while (!Object.hasOwn(base, "addEventListener")) base = Object.getPrototypeOf(base);
  if (base[PATCHED]) return;
  const add = base.addEventListener;
  base.addEventListener = function (type, fn, opts) { record(this, type, fn); return add.call(this, type, fn, opts); };
  const rm = base.removeEventListener;
  base.removeEventListener = function (type, fn, opts) { unrecord(this, type, fn); return rm.call(this, type, fn, opts); };
  base[PATCHED] = true;
}
function record(target, type, fn) {
  LISTENED.push(type);
  ((LISTENERS.get(target) ?? LISTENERS.set(target, {}).get(target))[type] ??= []).push(fn);
}
// a removal drops the listener from the record, so listeners() shows what is still registered (a test can see a leaked one)
function unrecord(target, type, fn) {
  const list = LISTENERS.get(target)?.[type];
  const i = list ? list.indexOf(fn) : -1;
  if (i >= 0) list.splice(i, 1);
}

const num = (a, d) => (a == null || !Number.isFinite(+a) ? d : +a);
function rangeValue(n, raw) {
  const min = num(n.getAttribute("min"), 0), max = num(n.getAttribute("max"), 100);
  const st = n.getAttribute("step") === "any" ? null : num(n.getAttribute("step"), 1) > 0 ? num(n.getAttribute("step"), 1) : 1;
  const clamp = (x) => Math.min(max, Math.max(min, x));
  let v = clamp(raw === "" || !Number.isFinite(+raw) ? min + (max - min) / 2 : +raw);
  if (st != null) v = clamp(Math.round((min + Math.round((v - min) / st) * st) * 1e10) / 1e10);
  return String(v);
}

export function install() {
  // errorCapture disabled: a throwing listener makes dispatchEvent throw (the old fake rethrew; the default would hide it)
  const win = new Window({ url: 'http://localhost/', width: 1280, height: 800, settings: { errorCapture: 'disabled' } });
  patchListeners(win);
  const wadd = win.addEventListener; // the window is its own target, not a node
  win.addEventListener = function (type, fn, opts) { record(this, type, fn); return wadd.call(this, type, fn, opts); };
  const wrm = win.removeEventListener;
  win.removeEventListener = function (type, fn, opts) { unrecord(this, type, fn); return wrm.call(this, type, fn, opts); };
  for (const P of [win.Element.prototype, win.Document.prototype, win.DocumentFragment.prototype]) {
    const qsa = P.querySelectorAll;
    P.querySelectorAll = function (sel) { return [...qsa.call(this, sel)]; };
  }
  const kids = Object.getOwnPropertyDescriptor(win.Element.prototype, 'children').get;
  Object.defineProperty(win.Element.prototype, 'children', { configurable: true, get() { return [...kids.call(this)]; } });
  // happy-dom does not sanitize a range: a browser clamps its value to [min, max] and snaps it to the step (min + k·step; step absent: 1)
  const RANGE = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, "value");
  Object.defineProperty(win.HTMLInputElement.prototype, "value", { configurable: true,
    get() { const raw = RANGE.get.call(this); return this.getAttribute("type") === "range" ? rangeValue(this, raw) : raw; },
    set(v) { RANGE.set.call(this, v); } });
  // a browser focuses no node that is hidden (or below a hidden one) nor a natively disabled one; happy-dom focuses them all
  const focusOf = win.HTMLElement.prototype.focus;
  win.HTMLElement.prototype.focus = function () {
    for (let n = this; n; n = n.parentElement) if (n.hasAttribute("hidden")) return;
    if (this.disabled === true) return;
    focusOf.call(this);
  };
  // a node prints as its tag in an assertion message (the full happy-dom graph does not, and a failing equal on nodes hangs the run)
  for (const P of [win.Node.prototype]) P[Symbol.for("nodejs.util.inspect.custom")] = function () { return `[${this.nodeName}]`; };
  for (const k of GLOBALS) Object.defineProperty(globalThis, k, { value: win[k], writable: true, configurable: true });
  return win;
}
