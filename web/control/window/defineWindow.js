// The window contract (Phase 4). A window is bound once to its registry entry (window/registry.js) with the handlers the page calls:
//   hello   [stage, fn(hello)] | null   the bus's hello step (bus.js stage)
//   frame   [stage, fn(frame)] | null   the bus's frame step
//   gate    fn()                        applies the gate's reasons (why(kind), gate/gate.js) to the window's locks; every window has one
//   refused fn(text, action, type)      a refusal of a command it owns (route): its words, where the operator sees them; every window has one
//   cancel  fn() | null                 Escape / a dropped draft (the router's cancel), where the window has one
//   status  {set(text, kind), clear()}  the window's one status slot (notice policy consumes it through this interface only)
// A binding that misses a member, or names one the contract does not have, throws: the page does not start with a window half-declared.
// A window is bound once: a second bind of its id throws (makeBinder keeps the set; the page has one binder).
import { WINDOWS } from './registry.js';

const MEMBERS = Object.freeze(['hello', 'frame', 'gate', 'refused', 'cancel', 'status']);
const fn = (f) => typeof f === 'function';

// the status slot: set(text, kind) and clear(); sink(text, kind) (null: the words are kept, shown by nothing yet)
export function statusSlot(sink = null) {
  let text = '', kind = undefined;
  const set = (t, k) => { text = String(t ?? ''); kind = k; sink?.(text, kind); };
  return { set, clear: () => set('', undefined), text: () => text };
}

/**
 * The owner index of a registry (`windows`: {id: {owns}}): an exact key (type or type.action) → id; a prefix key (ends in `.` or `-`) → id,
 * longest first. A key two windows own is a bug: it throws. Pure: the page's index is ownerIndex(WINDOWS).
 */
export function ownerIndex(windows) {
  const exact = new Map(), prefix = [];
  const ownerOf = (key) => exact.get(key) ?? prefix.find(([k]) => k === key)?.[1];
  for (const [id, { owns }] of Object.entries(windows)) {
    for (const key of owns) {
      const other = ownerOf(key);
      if (other !== undefined) throw new Error(`window "${id}" owns "${key}", which "${other}" owns too`);
      if (key.endsWith('.') || key.endsWith('-')) prefix.push([key, id]);
      else exact.set(key, id);
    }
  }
  prefix.sort((a, b) => b[0].length - a[0].length);
  return { exact, prefix };
}

const OWNERS = ownerIndex(WINDOWS);

/** the registry id that answers a refusal of command type `re` (action, widget: the verb row's), by an owner index: null: the Now panel */
export function routeIn(index, re, action, widget) {
  if (re == null) return null;
  if (widget) { const w = String(widget); const hit = index.prefix.find(([k]) => w.startsWith(k)); if (hit) return hit[1]; }
  return (action != null && index.exact.get(`${re}.${action}`)) || index.exact.get(re) || null;
}
/** the page's route: routeIn over the registry's owners */
export const route = (re, action, widget) => routeIn(OWNERS, re, action, widget);

/**
 * The binder of a registry (`windows`, the page's is WINDOWS): `defineWindow(id, handlers)` and `bindAll(handlers)`, each id bound once.
 */
export function makeBinder(windows = WINDOWS) {
  const bound = new Set();
  function defineWindow(id, handlers) {
    if (!Object.hasOwn(windows, id)) throw new Error(`defineWindow: "${id}" is not in the registry (window/registry.js)`);
    if (handlers == null || typeof handlers !== 'object') throw new Error(`defineWindow "${id}": handlers is an object of the contract's members (gate, refused, ...), not ${handlers}`);
    const extra = Object.keys(handlers).filter((k) => !MEMBERS.includes(k));
    if (extra.length) throw new Error(`defineWindow "${id}": not a contract member: ${extra.join(', ')}`);
    if (!fn(handlers.gate)) throw new Error(`defineWindow "${id}": gate is missing (every window says why its controls wait: () => {} if none)`);
    if (!fn(handlers.refused)) throw new Error(`defineWindow "${id}": refused is missing (a refusal of its commands must land somewhere)`);
    for (const k of ['hello', 'frame']) {
      const s = handlers[k];
      if (s != null && !(Array.isArray(s) && s.length === 2 && Number.isFinite(s[0]) && fn(s[1]))) throw new Error(`defineWindow "${id}": ${k} is [stage, fn] or null`);
    }
    if (handlers.cancel != null && !fn(handlers.cancel)) throw new Error(`defineWindow "${id}": cancel is a function or null`);
    const status = handlers.status; // required: the window's one status line (notice/ inlineNote); no default sink
    if (!status || !fn(status.set) || !fn(status.clear)) throw new Error(`defineWindow "${id}": status is {set, clear}: its sink (a notice line) is required`);
    if (bound.has(id)) throw new Error(`defineWindow "${id}": bound twice (a window is bound once per page)`);
    bound.add(id);
    return Object.freeze({ id, owns: windows[id].owns, hello: handlers.hello ?? null, frame: handlers.frame ?? null, gate: handlers.gate,
      refused: handlers.refused, cancel: handlers.cancel ?? null, status });
  }
  /** binds every registry entry: `handlers` {id: members}; a missing or extra window throws. -> Map id → window, in registry order */
  function bindAll(handlers) {
    const missing = Object.keys(windows).filter((id) => !Object.hasOwn(handlers, id));
    const extra = Object.keys(handlers).filter((id) => !Object.hasOwn(windows, id));
    if (missing.length || extra.length) throw new Error(`bindAll: missing ${missing.join(', ') || '-'}; not in the registry ${extra.join(', ') || '-'}`);
    return new Map(Object.keys(windows).map((id) => [id, defineWindow(id, handlers[id])]));
  }
  return { defineWindow, bindAll };
}

const PAGE = makeBinder(WINDOWS);
/** binds one window of the page: `handlers` (the MEMBERS above) for the registry entry `id`. -> the window object the page holds */
export const defineWindow = PAGE.defineWindow;
/** binds every registry entry of the page: `handlers` {id: members}. -> Map id → window, in registry order */
export const bindAll = PAGE.bindAll;
