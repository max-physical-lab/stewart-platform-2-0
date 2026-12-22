// The component library (web/look/console.css .lib): every window of the page in two groups, Control and Monitor, behind
// one menu at the top left; a press puts a window on the desk or takes it off (its × does too). Any mix may be on the desk at once
// (the tabs this replaces showed one group at a time). What this machine cannot use is not in the menu at all (offer: a real
// machine has no Pitcher or Disturb, a platform rig no Legs). A window shows when it is on the desk AND its panel wants it
// (Pitcher in Balance…): the menu marks one that waits, with what it waits for (show(v, why)), in amber. What is on the desk is remembered in this browser.
// Wraps the desk (win/desk.js) panels get, so no panel changes.
import { setVar } from './style.js';
import { stateWord } from './notice/index.js';
import { ESC, onEscape } from './pointer.js';
import { el, toggle } from './ui.js';
import { store } from 'hwc/ui/dom.js';
import { defaultOf, groupsOf, WINDOWS } from './window/registry.js';

// a node made of several children (an icon, a label): the kit's button takes one node as its label
const fragment = (...nodes) => {
  const f = document.createDocumentFragment();
  f.append(...nodes.filter((n) => n != null));
  return f;
};

export const GROUPS = groupsOf(WINDOWS); // the menu's groups, from the registry's library fields (window/registry.js)
// a first visit's desk. Order: the registry's (it was the Control group's, then the rest): the set is the same, and the set is all a visit reads
export const DEFAULT = defaultOf(WINDOWS);
const KEY = 'stewart.library';
const load = () => {
  const v = store.get(KEY);
  return Array.isArray(v) ? v : null;
};
const keep = (ids) => store.set(KEY, ids);

/** @param {object} desk the desk (win/desk.js makeDesk); @returns the same desk for panels, add() wrapped, and a `tabs` handle */
export function library(desk) {
  const on = new Set(load() ?? DEFAULT); // ids on the desk (a window the page never makes is ignored)
  const wins = new Map(); // id -> {inner, want, title}
  const offered = new Map(); // id -> false: this machine has no use for it (not in the menu); absent: offered
  const listeners = [];
  const td = Object.create(desk);
  td.add = (opts) => {
    const rec = { inner: null, open: null, want: true, why: null, title: opts.title ?? opts.id, pinned: !!opts.pinned };
    if (rec.pinned)
      on.add(opts.id); // pinned (Power: the page's one E-stop): always on the desk, no ×, not in the menu
    const w = desk.add({ ...opts, onClose: rec.pinned ? null : () => td.tabs.away(opts.id, true) });
    rec.inner = w.show;
    rec.open = w.open;
    wins.set(opts.id, rec);
    // why: what a window that does not show waits for (the menu says it), e.g. 'Streaming or Move mode'
    w.show = (v, why = null) => {
      rec.want = v;
      rec.why = v ? null : why;
      rec.inner(v && on.has(opts.id));
      listeners.forEach((fn) => fn(opts.id));
    };
    if (!on.has(opts.id))
      rec.inner(false);
    return w;
  };
  td.tabs = {
    /** id off the desk (true) or onto it (false); its panel's own show(on) still decides. A pinned window is never taken off. */
    away(id, off) {
      if (on.has(id) === !off || wins.get(id)?.pinned)
        return;
      if (off)
        on.delete(id); else
        on.add(id);
      keep([...on]);
      const r = wins.get(id);
      if (r)
        r.inner(r.want && !off);
      listeners.forEach((fn) => fn(id));
    },
    isAway: (id) => !on.has(id),
    /** id's content in sight: on the desk, unfolded, over the others */
    open(id) {
      td.tabs.away(id, false);
      wins.get(id)?.open();
    },
    /** on the desk and its panel wants it: its refusals are seen where they land (refusals.js). A window the desk does not hold (the top
     *  bar, the console) is always shown */
    isShown: (id) => {
      const r = wins.get(id);
      return !r || (on.has(id) && r.want);
    },
    /** id -> {title, on (on the desk), want (its panel shows it), why (what it waits for)} | null (no such window on this page) */
    item: (id) => {
      const r = wins.get(id);
      return r && !r.pinned && offered.get(id) !== false ? { title: r.title, on: on.has(id), want: r.want, why: r.why } : null;
    },
    /** {id: bool}: which windows this machine can use (main.js, from hello) */
    offer(o) {
      for (const [id, v] of Object.entries(o))
      offered.set(id, !!v);
      listeners.forEach((fn) => fn(null));
    },
    onChange: (fn) => {
      listeners.push(fn);
    },
  };
  return td;
}

/** the menu: a disclosure button at the top left and its popover (the three groups); `phone`: a second disclosure for the console's
 *  foot. Rows are the kit's toggles, kept as nodes: a change updates them in place (the focus stays on the row that was pressed). */
export function libraryMenu(td) {
  const POP = 'lib-pop';
  const pop = el('div', { class: 'sys showpop libpop', id: POP, hidden: '' });
  let from = null; // the trigger that opened the popover: Escape and an outside press return to it
  const fab = toggle({ label: fragment(el('span', { class: 'ico', 'aria-hidden': 'true' }, '▦'), 'Components'), state: 'expanded', controls: POP,
    shape: 'pill', title: 'components: put windows on the desk or take them off', attrs: { class: 'lib-fab sys' }, onChange: (v) => open(fab, v) });
  const phone = toggle({ label: 'Components', state: 'expanded', controls: POP, shape: 'pill', title: 'components',
    attrs: { class: 'libbtn' }, onChange: (v) => open(phone, v) });
  const groups = new Map(); // group -> {h, box}
  const rows = new Map(); // id -> {t: the toggle, wait: the span that says what a window waits for}

  const makeGroup = (g) => {
    const h = el('h3', { id: `lib-h-${g.toLowerCase()}` }, g);
    const box = el('div', { class: 'libgrid', role: 'group', 'aria-labelledby': h.id });
    pop.append(h, box);
    const grp = { h, box };
    groups.set(g, grp);
    return grp;
  };
  const makeRow = (id) => {
    const wait = el('span', { class: 'wait' }, '');
    const name = el('span', {}, td.tabs.item(id).title);
    const label = fragment(el('i', { class: 'box', 'aria-hidden': 'true' }), name, wait);
    const t = toggle({ label, state: 'pressed', attrs: { class: 'libitem' }, title: null,
      onChange: () => {
        td.tabs.away(id, !t.get());
        update(id);
      } }); // the press: the window goes on or off the desk
    const r = { t, name, wait };
    rows.set(id, r);
    return r;
  };
  // the row as its window is now: its state, its wait and its title, set in place (no node is made or replaced)
  const update = (id) => {
    const r = rows.get(id);
    const it = td.tabs.item(id);
    if (!r)
      return;
    r.t.root.hidden = !it;
    if (!it)
      return;
    r.name.textContent = it.title; // a title is fixed at add() today; refreshed here so a re-added window's new one shows
    r.t.set(it.on);
    r.t.root.classList.toggle('na', !it.want);
    r.wait.hidden = it.want; // the wait's pill is there only while the window waits
    stateWord(r.wait, it.want ? '' : `waits: ${it.why ?? 'its mode'}`);
    r.t.retitle(!it.want ? `waits for ${it.why ?? 'its mode'}: it shows then${it.on ? '' : ', if it is on the desk'}`
      : it.on ? 'take it off the desk' : 'put it on the desk');
  };
  const paint = () => {
    if (pop.hidden)
      return;
    // Rows are made the first time their window is offered, appended at the end of their group's box: GROUPS is static, so a row
    // never changes group, and a window offered later lands after the rows already there (not in GROUPS order).
    for (const [g, ids] of Object.entries(GROUPS)) {
      const grp = groups.get(g) ?? makeGroup(g);
      let shown = 0;
      for (const id of ids) {
        if (!rows.has(id) && td.tabs.item(id))
          grp.box.append(makeRow(id).t.root);
        if (rows.has(id))
          update(id);
        if (td.tabs.item(id))
          shown += 1;
      }
      grp.h.hidden = grp.box.hidden = shown === 0;
    }
  };
  // one disclosure open at a time: the trigger that opened it says so (aria-expanded), the other says no
  const open = (t, v) => {
    pop.hidden = !v;
    if (v)
      from = t;
    for (const x of [fab, phone])
      x.set(v && x === t);
    if (!v)
      return;
    const r = t.root.getBoundingClientRect();
    setVar(pop, '--lib-x', `${Math.max(8, Math.min(r.left, window.innerWidth - 328))}px`);
    setVar(pop, '--lib-y', `${r.bottom + 8}px`);
    paint();
  };
  document.addEventListener('pointerdown', (e) => {
    if (!pop.hidden && !pop.contains(/** @type {Node} */ (e.target)) && !fab.root.contains(/** @type {Node} */ (e.target)) && !phone.root.contains(/** @type {Node} */ (e.target)))
    open(from, false);
  });
  onEscape(() => {
    if (!pop.hidden) {
    open(from, false);
    from.root.focus();
  }
    return false;
  }, ESC.dismiss);
  td.tabs.onChange(paint);
  document.body.append(fab.root, pop);
  return { fab: fab.root, phone: phone.root, pop };
}
