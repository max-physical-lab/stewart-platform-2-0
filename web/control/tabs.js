// The control page's workspace tabs (U7, docs/unify-plan/06 P3.8): Control, Monitor and Calibrate. Each tab is a group of windows; a
// tab shows its group and hides the rest, so the 3D view keeps the room. A window keeps what its panel asked (its show(on)): a tab
// change never undoes that choice, and a panel's choice never shows a window of another tab. Wraps the desk (win/desk.js) that panels
// get, so no panel changes; a window whose id is in no group is shown whenever its panel says so.
import { el } from './ui.js';

export const GROUPS = {
  Control: ['power', 'target', 'script', 'collision', 'pitcher', 'disturb', 'legs'],
  Monitor: ['now', 'time', 'drives', 'tracking', 'ball', 'camera', 'compare'],
  Calibrate: ['calibrate', 'runbook'],
};
const groupOf = (id) => Object.keys(GROUPS).find((g) => GROUPS[g].includes(id)) ?? null;

/** @param {object} desk the desk (win/desk.js makeDesk); @returns the same desk for panels, with add() tabbed and a `tabs` handle */
export function tabbed(desk) {
  let active = 'Control';
  const listeners = [];
  const wins = new Map(); // id -> { inner, want }: the desk's show and what the panel last asked
  const off = new Set(); // windows the user put away (the console's Pitcher / Disturb toggles): hidden whatever their panel asks
  const visible = (id) => !off.has(id) && (groupOf(id) == null || groupOf(id) === active);
  const td = Object.create(desk);
  td.add = (opts) => {
    const w = desk.add(opts);
    const inner = w.show, rec = { inner, want: true };
    wins.set(opts.id, rec);
    w.show = (on) => { rec.want = on; inner(on && visible(opts.id)); };
    if (!visible(opts.id)) inner(false);
    return w;
  };
  td.tabs = {
    names: Object.keys(GROUPS),
    get: () => active,
    /** name: a tab's name (GROUPS); the group's windows show as their panels asked, the others hide */
    set(name) {
      if (!(name in GROUPS) || name === active) return;
      active = name;
      for (const [id, r] of wins) r.inner(r.want && visible(id));
      listeners.forEach((fn) => fn(active));
    },
    onChange: (fn) => { listeners.push(fn); },
    /** id put away (on: true) or back; its panel's own show(on) still decides once it is back */
    away(id, on) {
      if (off.has(id) === on) return;
      if (on) off.add(id); else off.delete(id);
      const r = wins.get(id);
      if (r) r.inner(r.want && visible(id));
    },
    isAway: (id) => off.has(id),
  };
  return td;
}

/** the tab bar (a top-bar badge): one button per tab, the active one marked (aria-selected) */
export function tabBar(td) {
  const buttons = td.tabs.names.map((name) => el('button', { class: 'opt', role: 'tab', type: 'button', 'aria-selected': 'false',
    'data-tab': name, onclick: () => td.tabs.set(name) }, name));
  const sync = (name) => buttons.forEach((b) => b.setAttribute('aria-selected', String(b.getAttribute('data-tab') === name)));
  td.tabs.onChange(sync);
  sync(td.tabs.get());
  return { root: el('div', { class: 'sec tabs', role: 'tablist' }, ...buttons), buttons };
}
