// The hub this tab's line talks to. A tab starts on the hub that served its page; a press on a sibling hub of the same build
// (hubswitch.inPage) moves the line there without loading a page, and the choice is kept in the URL (?hub=<port>) so a reload
// stays on it. Per-machine URLs (the socket, a replay, the camera, the routines page) are built here; on the page's own hub they
// stay relative.
import { policy } from 'hwc/control/policy.js';
import { getJson } from 'hwc/shared/fetch.js';

const KEY = 'hub';
const parsed = (v) => (v != null && /^\d{1,5}$/.test(v) && Number(v) >= 1 && Number(v) <= 65535 ? Number(v) : null);
const own = () => Number(location.port || (location.protocol === 'https:' ? 443 : 80));
const state = { port: parsed(new URLSearchParams(globalThis.location?.search ?? '').get(KEY)) }; // null: the page's own hub
const away = () => state.port != null && state.port !== own();
// location.hostname keeps an IPv6 address's brackets: the host at another port is that name and the port
const at = () => (away() ? `${location.hostname}:${state.port}` : location.host);

export const hubTarget = {
  port: () => (away() ? state.port : own()),
  /** whether /api/hubs row `h` is the hub that served this page (its host:port is the page's own) */
  served: (h) => new URL(h.url).host === location.host,
  /** the origin to prefix a per-machine path with: '' on the page's own hub (a relative URL) */
  origin: () => (away() ? `${location.protocol}//${at()}` : ''),
  wsUrl: (query = '') => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${at()}/ws${query}`,
  set(p) {
    state.port = p === own() ? null : p;
    const u = new URL(location.href);
    if (state.port == null)
      u.searchParams.delete(KEY); else
      u.searchParams.set(KEY, String(state.port));
    history.replaceState(history.state, '', u);
  },
  /**
   * Before the line dials (start.js): a kept ?hub= is followed only to a hub a press could move to now (hubswitch.inPage: a
   * sibling of the page's build, up); otherwise the tab starts on the page's own hub.
   * A bookmark to a hub that is down, rebuilt, or not a sibling would leave the page waiting for a hello that never comes, or
   * talking to a build it was not written for. A page loaded by a name deploy/ops.json does not list (localhost) is no hub's
   * (no `self` row): it stays on its own hub, as its switcher loads pages (hubswitch.inPage). get(): the page's own /api/hubs, given
   * up after policy.hub.settle (a hub that does not answer: the own hub, not a page held on "connecting").
   */
  // (get is async: a throw in it, even before its fetch, is a refusal the own hub follows)
  async settle({ get = async () => getJson('/api/hubs', { signal: AbortSignal.timeout(policy.hub.settle) }) } = {}) {
    if (!away()) {
      if (new URLSearchParams(location.search).has(KEY))
      this.set(null);
      return;
    } // its own hub, or no port: no parameter
    const hubs = await get().then((d) => d?.hubs ?? [], () => []);
    const page = hubs.find((h) => h.self), there = hubs.find((h) => h.port === state.port);
    const ok = page?.sha != null && there?.up && there.sha === page.sha;
    if (!ok)
      this.set(null);
  },
};
