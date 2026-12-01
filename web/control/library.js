// The component library (look/console.css .lib): every window of the page in three groups — Control, Calibration, Monitor — behind
// one menu at the top left; a press puts a window on the desk or takes it off (its × does too). Any mix may be on the desk at once
// (the tabs this replaces showed one group at a time). What this machine cannot use is not in the menu at all (offer: a real
// machine has no Pitcher or Disturb, a platform rig no Legs). A window shows when it is on the desk AND its panel wants it
// (Collision in Streaming or Move…): the menu marks one that waits, with what it waits for (show(v, why)), in amber. What is on the desk is remembered in this browser.
// Wraps the desk (win/desk.js) panels get, so no panel changes.
import { ESC, onEscape } from './pointer.js';
import { button, el } from './ui.js';
import { store } from 'hwc/ui/dom.js';

// a node made of several children (an icon, a label): the kit's button takes one node as its label
const fragment = (...nodes) => { const f = document.createDocumentFragment(); f.append(...nodes.filter((n) => n != null)); return f; };

export const GROUPS = {
  Control: ['power', 'target', 'pitcher', 'disturb', 'legs'],
  Calibration: ['calibrate', 'collision'],
  Monitor: ['now', 'time', 'drives', 'tracking', 'ball', 'camera', 'compare'],
};
export const DEFAULT = [...GROUPS.Control, 'collision', 'now', 'time']; // a first visit's desk
const KEY = 'stewart.library';
const load = () => { const v = store.get(KEY); return Array.isArray(v) ? v : null; };
const keep = (ids) => store.set(KEY, ids);

/** @param {object} desk the desk (win/desk.js makeDesk); @returns the same desk for panels, add() wrapped, and a `tabs` handle */
export function library(desk) {
  const on = new Set(load() ?? DEFAULT); // ids on the desk (a window the page never makes is ignored)
  const wins = new Map(); // id -> {inner, want, title}
  const offered = new Map(); // id -> false: this machine has no use for it (not in the menu); absent: offered
  const listeners = [];
  const td = Object.create(desk);
  td.add = (opts) => {
    const rec = { inner: null, want: true, why: null, title: opts.title ?? opts.id, pinned: !!opts.pinned };
    if (rec.pinned) on.add(opts.id); // pinned (Power: the page's one E-stop): always on the desk, no ×, not in the menu
    const w = desk.add({ ...opts, onClose: rec.pinned ? null : () => td.tabs.away(opts.id, true) });
    rec.inner = w.show;
    wins.set(opts.id, rec);
    // why: what a window that does not show waits for (the menu says it), e.g. 'Streaming or Move mode'
    w.show = (v, why = null) => { rec.want = v; rec.why = v ? null : why; rec.inner(v && on.has(opts.id)); listeners.forEach((fn) => fn(opts.id)); };
    if (!on.has(opts.id)) rec.inner(false);
    return w;
  };
  td.tabs = {
    /** id off the desk (true) or onto it (false); its panel's own show(on) still decides */
    away(id, off) {
      if (on.has(id) === !off || wins.get(id)?.pinned) return;
      if (off) on.delete(id); else on.add(id);
      keep([...on]);
      const r = wins.get(id);
      if (r) r.inner(r.want && !off);
      listeners.forEach((fn) => fn(id));
    },
    isAway: (id) => !on.has(id),
    /** id -> {title, on (on the desk), want (its panel shows it), why (what it waits for)} | null (no such window on this page) */
    item: (id) => { const r = wins.get(id); return r && !r.pinned && offered.get(id) !== false ? { title: r.title, on: on.has(id), want: r.want, why: r.why } : null; },
    /** {id: bool}: which windows this machine can use (main.js, from hello) */
    offer(o) { for (const [id, v] of Object.entries(o)) offered.set(id, !!v); listeners.forEach((fn) => fn(null)); },
    onChange: (fn) => { listeners.push(fn); },
  };
  return td;
}

/** the menu: a button at the top left and its popover (the three groups); `phone`: a second button for the console's foot */
export function libraryMenu(td) {
  const pop = el('div', { class: 'sys showpop libpop', hidden: '', role: 'menu' });
  const fab = button(fragment(el('span', { class: 'ico', 'aria-hidden': 'true' }, '▦'), 'Components'), () => open(fab, pop.hidden),
    { shape: 'pill', title: 'components: put windows on the desk or take them off', attrs: { class: 'lib-fab sys' } });
  const phone = button('Components', () => open(phone, pop.hidden), { shape: 'pill', title: 'components', attrs: { class: 'libbtn' } });
  const row = (id) => {
    const it = td.tabs.item(id);
    if (!it) return null;
    const b = button(fragment(el('i', { class: 'box', 'aria-hidden': 'true' }), it.title,
      it.want ? null : el('span', { class: 'wait' }, `waits: ${it.why ?? 'its mode'}`)),
    () => { td.tabs.away(id, it.on); paint(); },
    { attrs: { class: it.on ? 'libitem on' : 'libitem', role: 'menuitemcheckbox', 'aria-checked': String(it.on) },
      title: !it.want ? `waits for ${it.why ?? 'its mode'}: it shows then${it.on ? '' : ', if it is on the desk'}` : it.on ? 'take it off the desk' : 'put it on the desk' });
    if (!it.want) b.classList.add('na');
    return b;
  };
  const paint = () => {
    if (pop.hidden) return;
    pop.replaceChildren(...Object.entries(GROUPS).flatMap(([g, ids]) => {
      const items = ids.map(row).filter(Boolean);
      return items.length ? [el('h3', {}, g), el('div', { class: 'libgrid' }, ...items)] : [];
    }));
  };
  const open = (b, v) => {
    pop.hidden = !v;
    for (const x of [fab, phone]) x.classList.toggle('on', v && x === b);
    if (!v) return;
    const r = b.getBoundingClientRect();
    pop.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - 328))}px`; pop.style.top = `${r.bottom + 8}px`;
    paint();
  };
  document.addEventListener('pointerdown', (e) => { if (!pop.hidden && !pop.contains(/** @type {Node} */ (e.target)) && !fab.contains(/** @type {Node} */ (e.target)) && !phone.contains(/** @type {Node} */ (e.target))) open(fab, false); });
  onEscape(() => { open(fab, false); return false; }, ESC.dismiss);
  td.tabs.onChange(paint);
  document.body.append(fab, pop);
  return { fab, phone, pop };
}
