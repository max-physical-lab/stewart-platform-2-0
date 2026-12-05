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
  if (kind === 'sim') return { label, state: 'running', tone: 'up' };
  if (h.view === 'both') return { label, state: 'real + sim', tone: 'up' };
  return { label, state: h.power ? `drives ${h.power}` : 'running', tone: 'up' };
}

/**
 * Paints `rows` (/api/hubs hubs) as one link per hub in `root`, made on first sight: the words and tone of hubView, the title, the href of a hub that runs and is not
 * this tab's, aria-current. The one painter of every hub picker (this switcher, the routines page's: web/control/script/hubs.js); what differs is `how`:
 * make() -> {a, label, state} (the link and the two nodes that take the words), title(h, v), href(h).
 * @param {HTMLElement} root @param {Map<string, any>} segs @param {any[]} rows @param {{make: () => any, title: (h: any, v: any) => string, href: (h: any) => string}} how
 */
export function paintHubs(root, segs, rows, how) {
  root.hidden = !rows.length;
  for (const h of rows) {
    let s = segs.get(h.name);
    if (!s) { s = how.make(); s.a.dataset.hub = h.name; segs.set(h.name, s); root.append(s.a); }
    const v = hubView(h);
    put(s.label, v.label); put(s.state, v.state);
    s.a.dataset.tone = v.tone;
    s.a.dataset.kind = h.kind ?? h.name;
    s.a.title = how.title(h, v);
    if (h.up && !h.self) s.a.setAttribute('href', how.href(h)); else s.a.removeAttribute('href');
    s.a.setAttribute('aria-current', h.self ? 'page' : 'false');
  }
}

/** polls `get()` (the /api/hubs document) every policy.hub.poll while the page is visible, each answer to `paint` (an unreachable hub: the page's own link says so) */
export function pollHubs(get, every, paint) {
  const poll = () => {
    if (typeof document.visibilityState === 'string' && document.visibilityState !== 'visible') return;
    get().then(paint, () => {});
  };
  poll();
  every(poll, policy.hub.poll);
}

/** get(): the /api/hubs document (fetch by default) -> {root} */
export function hubSwitch({ get = () => fetch('/api/hubs').then((r) => r.json()), every = policy.every,
  view = new URLSearchParams(globalThis.location?.search ?? '').get('view') } = {}) {
  const root = el('nav', { class: 'hubs sys', 'aria-label': 'switch machine', hidden: '' });
  const segs = new Map(); // name -> {a, label, state}
  const how = {
    make: () => {
      const label = el('b', {}, ''), state = el('span', { class: 'hstate' }, '');
      const a = el('a', { class: 'hub' }, el('i', { class: 'dot', 'aria-hidden': 'true' }), label, state);
      return { a, label, state };
    },
    title: (h, v) => (!h.up ? `${v.label}: its hub does not answer (${h.why ?? 'down'})` : h.self ? `${v.label}: this tab's machine` : `open ${v.label}'s playground in this tab (⌘/Ctrl-click: a new tab)`),
    href: (h) => h.url,
  };
  const paint = (doc) => paintHubs(root, segs, (doc?.hubs ?? []).map((h) => ({ ...h, self: h.self && (h.view ?? null) === view })), how); // this hub, and this view of it
  pollHubs(get, every, paint);
  document.body.append(root);
  // where the switcher ends (--hubs-bottom): on a phone the console starts under it, whatever its rows wrap to (console-phone.css)
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => setVar(document.documentElement, '--hubs-bottom', `${root.getBoundingClientRect().bottom}px`)).observe(root);
  return { root, paint };
}
