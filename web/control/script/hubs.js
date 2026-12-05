// The machine picker of the routines page: one segment per hub (SIM, REAL: /api/hubs, host/tools/hubs.py), this tab's lit, the others links to that
// hub's own /script.html. A routine is kept by the hub that saved it (SIM and REAL share a routines folder by deployment, not by this page), and a run
// belongs to the hub that ran it, so the choice is a link to another page of the same kind, never a switch inside this one. hubswitch.js's view words are reused.
import { policy } from '../policy.js';
import { paintHubs, pollHubs } from '../hubswitch.js';
import { el } from '../ui.js';

/** @param {{get?: () => Promise<any>, every?: Function}} o @returns {{root: HTMLElement}} */
export function hubPicker({ get = () => fetch('/api/hubs').then((r) => r.json()), every = policy.every } = {}) {
  const root = el('nav', { class: 'rhubs', 'aria-label': 'which machine', hidden: '' });
  const segs = new Map();
  const how = {
    make: () => {
      const label = el('b'), state = el('span', { class: 'muted' });
      return { a: el('a', { class: 'rhub' }, label, state), label, state };
    },
    title: (h, v) => (h.self ? 'this tab’s machine' : h.up ? `open the routines page of ${v.label}` : `${v.label}: its hub does not answer`),
    href: (h) => new URL('/script.html', h.url).href,
  };
  pollHubs(get, every, (doc) => paintHubs(root, segs, (doc?.hubs ?? []).filter((h) => !h.view), how)); // (the plain hubs: a hub's other views are the Playground's)
  return { root };
}
