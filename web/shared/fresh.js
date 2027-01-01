// A page is always the build of the host it talks to. The host stamps the build it runs into the page it serves
// (<meta name="build">, host/server.py page), so a page knows its own; this asks the host its machine is on which build it runs
// now (/api/deploy's `build`, the same constant) and loads the page again when they differ. An open tab, one in the background and
// one brought back by Back all follow a deploy by themselves: the timer runs on in each. A new build means the host restarted, which
// ended the lease this tab may have held, so nothing it was driving is cut off. No stamp (outside git): it stays as it is.
// Its own <script> in every page, so a page whose own code fails to start still follows.
import { getJson } from 'hwc/shared/fetch.js';

const EVERY = 2000; // ms: between two asks, and the longest wait for an answer; a host restart takes longer

const line = { origin: () => '' }; // the host this page's machine is on: its own ('')
/** `origin()`: the origin of the hub the page's line is on (web/control/hubtarget.js), '' for the page's own */
export const freshAt = (origin) => {
  line.origin = origin;
};

/** the build stamped into this page, null when there is none */
export const loadedBuild = (doc = document) => doc.querySelector?.('meta[name="build"]')?.getAttribute('content') || null;

/** where the page of the host at `origin` is: this address there, without ?hub= (that page starts on its own hub). Pure. */
export function pageAt(href, origin) {
  const u = new URL(href), to = new URL(`${u.pathname}${u.search}${u.hash}`, origin);
  to.searchParams.delete('hub');
  return to.href;
}

function leave(origin) {
  if (!origin || origin === location.origin)
    location.reload(); else
    location.replace(pageAt(location.href, origin));
}

/** asks every EVERY ms, and leaves once when the answer names another build; a host that does not answer (restarting) is asked again */
export function keepFresh({ loaded = loadedBuild(), get = getJson, go = leave, every = setInterval } = {}) {
  if (loaded == null)
    return;
  let left = false;
  every(async () => {
    const origin = line.origin();
    const now = await get(`${origin}/api/deploy`, { cache: 'no-store', signal: AbortSignal.timeout(EVERY) }).catch(() => null);
    if (left || now == null || now.build === loaded || origin !== line.origin()) // (the line moved meanwhile: the next ask is the new hub's)
      return;
    left = true;
    go(origin);
  }, EVERY);
}

if (globalThis.document)
  keepFresh();
