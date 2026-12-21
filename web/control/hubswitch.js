// The machine switcher (web/look/console.css .hubs): a card at the top center with one segment per machine's hub — SIM, REAL
// (/api/hubs, host/tools/hubs.py: deploy/ops.json's hubs as each answers now) — this tab's lit in its machine's color, each
// saying whether it runs (a real hub: its drives' power). A segment is a link to that hub's playground (⌘/Ctrl-click: a new tab);
// a plain press moves this tab's line there without loading again (`onSwitch`: link.js retarget) when the hub runs the page's own
// build, else it loads that page. A hub that does not answer is not a link. The choice is this tab's, never shared: another
// browser stays on the machine it watches; every page on one hub sees the same machine (its one host).
import { policy } from './policy.js';
import { el, put } from './ui.js';
import { setVar } from './style.js';
import { hubTarget } from './hubtarget.js';
import { getJson } from '../shared/fetch.js';


// a hub (/api/hubs row) -> {label, state, tone}: pure
export function hubView(h) {
  const kind = h.kind ?? h.name, label = h.kind && h.kind !== h.name ? `${h.name.toUpperCase()} · ${h.kind}` : h.name.toUpperCase();
  if (!h.up)
    return { label, state: 'not running', tone: 'down' };
  if (h.self)
    return { label, state: 'this tab', tone: 'self' };
  if (kind === 'sim')
    return { label, state: 'running', tone: 'up' };
  return { label, state: h.power ? `drives ${h.power}` : 'running', tone: 'up' };
}

/**
 * Paints `rows` (/api/hubs hubs) as one link per hub in `root`, made on first sight: the words and tone of hubView, the title, the href of a hub that runs and is not
 * this tab's, aria-current. The painter of the hub switcher; what differs is `how`:
 * make() -> {a, label, state} (the link and the two nodes that take the words), title(h, v), href(h).
 * @param {HTMLElement} root @param {Map<string, any>} segs @param {any[]} rows @param {{make: () => any, title: (h: any, v: any) => string, href: (h: any) => string}} how
 */
function paintHubs(root, segs, rows, how) {
  root.hidden = !rows.length;
  for (const h of rows) {
    let s = segs.get(h.name);
    if (!s) {
      s = how.make();
      s.a.dataset.hub = h.name;
      segs.set(h.name, s);
      root.append(s.a);
    }
    const v = hubView(h);
    put(s.label, v.label);
    put(s.state, v.state);
    s.a.dataset.tone = v.tone;
    s.a.dataset.kind = h.kind ?? h.name;
    s.a.title = how.title(h, v);
    if (h.up && !h.self)
      s.a.setAttribute('href', how.href(h)); else
      s.a.removeAttribute('href');
    s.a.setAttribute('aria-current', h.self ? 'page' : 'false');
  }
}

/** polls `get()` (the /api/hubs document) every policy.hub.poll while the page is visible, each answer to `paint`;
 * an unanswered poll goes to `fail` (the last paint stays, marked stale there: silence here would pass it off as now).
 * Polls may overlap (a slow answer outlives its tick): only the newest poll may paint or fail — an older poll's late
 * answer or failure is dropped, never painted over a newer poll's paint nor marking it stale
 * @param {(e: any) => void} [fail] */
function pollHubs(get, every, paint, fail = () => {}) {
  let seq = 0;
  const poll = () => {
    if (typeof document.visibilityState === 'string' && document.visibilityState !== 'visible')
      return;
    const mine = ++seq;
    get().then((doc) => {
      if (mine === seq)
        paint(doc);
    }, (e) => {
      if (mine === seq)
        fail(e);
    });
  };
  poll();
  every(poll, policy.hub.poll);
}

/**
 * Whether pressing hub `h` moves this tab's line (no load): the hub is up and runs the build of the hub that served the page
 * (`page`: its /api/hubs row; another build may not speak this page's protocol). Pure.
 */
export function inPage(h, page) {
  return !!(page && h.up && h.sha != null && h.sha === page.sha);
}

/**
 * get(): the /api/hubs document (by default the hub this tab's line is on answers: a hub that served the page and went away, a deploy, does not
 * freeze the switcher; its sibling_cors lets the page read it); onSwitch(h): move this tab's line to hub h (none: every press loads its page) -> {root}
 */
export function hubSwitch({ here = hubTarget, get = () => getJson(`${here.origin()}/api/hubs`, { signal: AbortSignal.timeout(policy.hub.poll) }), every = policy.every, onSwitch = null } = {}) {
  const root = el('nav', { class: 'hubs sys', 'aria-label': 'switch machine', hidden: '' });
  const segs = new Map(); // name -> {a, label, state}
  let last = null, page = null; // the latest document; the row of the hub that served the page, as first seen: its build (the page's, whatever that hub runs later)
  const how = {
    make: () => {
      const label = el('b', {}, ''), state = el('span', { class: 'hstate' }, '');
      const a = el('a', { class: 'hub' }, el('i', { class: 'dot', 'aria-hidden': 'true' }), label, state);
      a.addEventListener('click', (e) => { // a plain press on a hub this tab can move to: the line moves, the page stays
        const h = last?.hubs?.find((r) => r.name === a.dataset.hub);
        if (!onSwitch || !h || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0 || !a.hasAttribute('href') || !inPage(h, page))
          return;
        e.preventDefault();
        onSwitch(h);
        paint(last);
      });
      return { a, label, state };
    },
    title: (h, v) => (!h.up ? `${v.label}: its hub does not answer (${h.why ?? 'down'})` : h.self ? `${v.label}: this tab's machine`
      : onSwitch && inPage(h, page) ? `switch this tab to ${v.label} (⌘/Ctrl-click: its page in a new tab)` : `open ${v.label}'s playground in this tab (⌘/Ctrl-click: a new tab)`),
    href: (h) => h.url,
  };
  const mine = (h) => (onSwitch ? h.port === here.port() : h.self); // the hub this tab's line is on
  const paint = (doc) => {
    delete root.dataset.stale;
    last = doc;
    const row = (doc?.hubs ?? []).find(here.served); // `self` is the answering hub's, which is not the page's once the line moved
    if (!page && row?.up && row.sha != null)
      page = row;
    paintHubs(root, segs, (doc?.hubs ?? []).map((h) => ({ ...h, self: !!mine(h) })), how);
  };
  pollHubs(get, every, paint, () => {
    root.dataset.stale = 'true';
    for (const s of segs.values())
      s.a.dataset.tone = 'down';
  });
  document.body.append(root);
  // where the switcher ends (--hubs-bottom): on a phone the console starts under it, whatever its rows wrap to (console-phone.css)
  if (typeof ResizeObserver !== 'undefined')
    new ResizeObserver(() => setVar(document.documentElement, '--hubs-bottom', `${root.getBoundingClientRect().bottom}px`)).observe(root);
  return { root, paint };
}
