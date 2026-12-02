// The machine switcher (web/look/console.css .hubs): a card at the top center with one segment per machine's hub — SIM, REAL
// (/api/hubs, host/tools/hubs.py: deploy/endpoints.json's hubs as each answers now) — this tab's lit in its machine's color, each
// saying whether it runs (a real hub: its drives' power). A segment is a link to that hub's playground: a press moves this tab
// there (⌘/Ctrl-click: a new tab), a hub that does not answer is not a link. The choice is this tab's, never shared: another
// browser stays on the machine it watches; every page on one hub sees the same machine (its one host). A hub's views are more
// segments on it (h.view: BOTH, the real machine with its shadow beside it, ?view=both): this tab is the one whose view it shows.
import { policy } from './policy.js';
import { el, put } from './ui.js';
import { setVar } from './style.js';


// a hub (/api/hubs row) -> {label, state, tone}: pure
export function hubView(h) {
  const kind = h.kind ?? h.name, label = h.kind && h.kind !== h.name ? `${h.name.toUpperCase()} · ${h.kind}` : h.name.toUpperCase();
  if (!h.up) return { label, state: 'not running', tone: 'down' };
  if (h.self) return { label, state: 'this tab', tone: 'self' };
  if (kind === 'sim') return { label, state: 'running · switch', tone: 'up' };
  if (h.view === 'both') return { label, state: 'real + sim · switch', tone: 'up' };
  return { label, state: h.power ? `drives ${h.power} · switch` : 'running · switch', tone: 'up' };
}

/** get(): the /api/hubs document (fetch by default) -> {root} */
export function hubSwitch({ get = () => fetch('/api/hubs').then((r) => r.json()), every = policy.every,
  view = new URLSearchParams(globalThis.location?.search ?? '').get('view') } = {}) {
  const root = el('nav', { class: 'hubs sys', 'aria-label': 'switch machine', hidden: '' });
  const segs = new Map(); // name -> {a, label, state}
  const paint = (doc) => {
    const rows = (doc?.hubs ?? []).map((h) => ({ ...h, self: h.self && (h.view ?? null) === view })); // this hub, and this view of it
    root.hidden = !rows.length;
    for (const h of rows) {
      let s = segs.get(h.name);
      if (!s) {
        s = { a: el('a', { class: 'hub', 'data-hub': h.name }), label: el('b', {}, ''), state: el('span', { class: 'hstate' }, '') };
        s.a.append(el('i', { class: 'dot', 'aria-hidden': 'true' }), s.label, s.state);
        segs.set(h.name, s);
        root.append(s.a);
      }
      const v = hubView(h);
      put(s.label, v.label); put(s.state, v.state);
      s.a.dataset.tone = v.tone;
      s.a.dataset.kind = h.kind ?? h.name;
      s.a.title = !h.up ? `${v.label}: its hub does not answer (${h.why ?? 'down'})` : h.self ? `${v.label}: this tab's machine`
        : `open ${v.label}'s playground in this tab (⌘/Ctrl-click: a new tab)`;
      if (h.up && !h.self) s.a.setAttribute('href', h.url); else s.a.removeAttribute('href');
      s.a.setAttribute('aria-current', h.self ? 'page' : 'false');
    }
  };
  const poll = () => {
    if (typeof document.visibilityState === 'string' && document.visibilityState !== 'visible') return;
    get().then(paint, () => {}); // this hub unreachable: the page's own link says so
  };
  poll();
  every(poll, policy.hub.poll);
  document.body.append(root);
  // where the switcher ends (--hubs-bottom): on a phone the console starts under it, whatever its rows wrap to (console-phone.css)
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => setVar(document.documentElement, '--hubs-bottom', `${root.getBoundingClientRect().bottom}px`)).observe(root);
  return { root, paint };
}
