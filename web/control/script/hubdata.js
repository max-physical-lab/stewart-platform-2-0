// The recorded runs of every hub, read for the data view (rundata.js). Which hubs there are is /api/hubs (host/tools/hubs.py: the plain views, each as it
// answers now); a hub that is up answers GET /api/runs (host/tools/runsinfo.py: {kind, runs}) and its documents at /runs/<name>.json. A sibling hub's page
// may read both (hwc.serve.access answers a sibling's GET with its Origin), so this page lists both machines' data and neither hub holds the other's.
// `kind` (emu | real) is the label every run of that hub carries: it appears only here, as a label on data. A page loaded by a name /api/hubs does not
// list (a local hub) is its own hub's only.

/** @typedef {{name: string, origin: string, self: boolean, kind: string | null, runs: any[], error: string | null}} HubData */

const json = async (url) => {
  const r = await fetch(url);
  if (!r.ok)
    throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
};

/** the hubs to read: /api/hubs' plain views that are up (this page's own first), or this hub alone when /api/hubs lists none of them as this page's */
export function hubsToRead(doc) {
  const rows = (doc?.hubs ?? []).filter((h) => !h.view && h.up);
  const own = rows.find((h) => h.self);
  const list = [own ? { name: own.name, origin: '', self: true, kind: own.kind ?? null } : { name: 'this hub', origin: '', self: true, kind: null },
    ...rows.filter((h) => !h.self).map((h) => ({ name: h.name, origin: new URL(h.url).origin, self: false, kind: h.kind ?? null }))];
  return list;
}

/** every hub's catalogue (a hub that does not answer, or answers in an older build with no /api/runs: its row says why; /api/hubs itself
 * not answering is an error row of its own, and this hub alone is still read) @returns {Promise<HubData[]>} */
export async function readHubs({ get = json } = {}) {
  let doc = null, hubsError = null;
  try {
    doc = await get('/api/hubs');
  } catch (e) {
    hubsError = `no list of hubs: ${e.message}`;
  }
  const rows = await Promise.all(hubsToRead(doc).map(async (h) => {
    try {
      const d = await get(`${h.origin}/api/runs`);
      return { ...h, kind: d.kind ?? h.kind, runs: d.runs ?? [], error: null };
    } catch (e) {
      return { ...h, runs: [], error: `no list from ${h.name}: ${e.message}` };
    }
  }));
  return hubsError ? [{ name: 'hubs', origin: '', self: false, kind: null, runs: [], error: hubsError }, ...rows] : rows;
}

/** a run's document (hwc.run/1) from the hub that recorded it */
export const readRun = (hub, name, { get = json } = {}) => get(`${hub.origin}/runs/${encodeURIComponent(name)}.json`);
