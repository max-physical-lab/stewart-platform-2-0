// The hub this tab's line talks to. A tab starts on the hub that served its page; a press on a sibling hub of the same build
// (hubswitch.inPage) moves the line there without loading a page, and the choice is kept in the URL (?hub=<port>) so a reload
// stays on it. Per-machine URLs (the socket, a replay, the camera) are built here; on the page's own hub they stay relative.
const KEY = 'hub';
const parsed = (v) => (v != null && /^\d{1,5}$/.test(v) ? Number(v) : null);
const own = () => Number(location.port || (location.protocol === 'https:' ? 443 : 80));
const state = { port: parsed(new URLSearchParams(globalThis.location?.search ?? '').get(KEY)) }; // null: the page's own hub
const bracket = (host) => (host.includes(':') ? `[${host}]` : host);
const away = () => state.port != null && state.port !== own();

export const hubTarget = {
  port: () => (away() ? state.port : own()),
  isOwn: () => !away(),
  /** the origin to prefix a per-machine path with: '' on the page's own hub (a relative URL) */
  origin: () => (away() ? `${location.protocol}//${bracket(location.hostname)}:${state.port}` : ''),
  wsUrl: (query = '') => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${away() ? `${bracket(location.hostname)}:${state.port}` : location.host}/ws${query}`,
  set(p) {
    state.port = p === own() ? null : p;
    const u = new URL(location.href);
    if (state.port == null) u.searchParams.delete(KEY); else u.searchParams.set(KEY, String(state.port));
    history.replaceState(history.state, '', u);
  },
};
