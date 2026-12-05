// The machine picker of the routines page: one segment per hub (SIM, REAL: /api/hubs, host/tools/hubs.py), this tab's lit, the others links to that
// hub's own /script.html. A routine is kept by the hub that saved it (SIM and REAL share a routines folder by deployment, not by this page), and a run
// belongs to the hub that ran it, so the choice is a link to another page of the same kind, never a switch inside this one. hubswitch.js's view words are reused.
import { policy } from '../policy.js';
import { hubView } from '../hubswitch.js';
import { el, put, retitle } from '../ui.js';

/** @param {{get?: () => Promise<any>, every?: Function}} o @returns {{root: HTMLElement}} */
export function hubPicker({ get = () => fetch('/api/hubs').then((r) => r.json()), every = policy.every } = {}) {
  const root = el('nav', { class: 'rhubs', 'aria-label': 'which machine', hidden: '' });
  const segs = new Map();
  const paint = (doc) => {
    const rows = (doc?.hubs ?? []).filter((h) => !h.view); // (the plain hubs: a hub's other views are the Playground's)
    root.hidden = !rows.length;
    for (const h of rows) {
      let s = segs.get(h.name);
      if (!s) { s = { a: el('a', { class: 'rhub', 'data-hub': h.name }), word: el('b'), state: el('span', { class: 'muted' }) }; s.a.append(s.word, s.state); segs.set(h.name, s); root.append(s.a); }
      const v = hubView(h);
      put(s.word, v.label); put(s.state, v.state);
      s.a.dataset.tone = v.tone;
      s.a.dataset.kind = h.kind ?? h.name;
      if (h.up && !h.self) s.a.setAttribute('href', new URL('/script.html', h.url).href); else s.a.removeAttribute('href');
      s.a.setAttribute('aria-current', h.self ? 'page' : 'false');
      retitle(s.a, h.self ? 'this tab’s machine' : h.up ? `open the routines page of ${v.label}` : `${v.label}: its hub does not answer`);
    }
  };
  const poll = () => { if (document.visibilityState === 'visible') get().then(paint, () => {}); };
  poll();
  every(poll, policy.hub.poll);
  return { root };
}
