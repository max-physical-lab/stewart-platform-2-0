// The vision rows this page has seen (Phase 9: split from vision.js): the host's cal.vision rows, oldest first. A row is taken once: one at or
// before the last row seen is a repeat (the poll asks for the rows after `since`). Its two downloads are the rows as JSON and as CSV. The
// rows are the host's: nothing here computes a measurement, and the page keeps every row it was sent (the host keeps the last hour).
import { LEGS } from '../common.js';

/** the rows of this page, and the `since` the next poll asks from */
export function visionRows() {
  const rows = [];
  let since = null;
  return {
    /** the rows of a reply that are new (after `since`), in their order; each is kept, and `since` moves to the last one */
    take(list) {
      const fresh = [];
      for (const r of list ?? []) {
        if (since != null && r.at <= since)
          continue;
        rows.push(r);
        since = r.at;
        fresh.push(r);
      }
      return fresh;
    },
    /** the poll's `since` (null: none seen yet, the poll asks for all) */
    since: () => since,
    /** how many rows this page has */
    count: () => rows.length,
    /** the seconds from the first row to the last (0 with fewer than two rows) */
    span: () => (rows.length ? rows[rows.length - 1].at - rows[0].at : 0),
    json: () => JSON.stringify(rows, null, 1),
    csv: () => ['at,ok,why,' + LEGS.map((i) => `leg${i}_deg`).join(',') + ',rms_deg,rms_px,corners,trusted']
      .concat(rows.map((r) => [new Date(r.at * 1000).toISOString(), r.ok, JSON.stringify(r.why ?? ''), ...LEGS.map((i) => r.e_deg?.[i] ?? ''),
        r.rms_deg ?? '', r.rms_px ?? '', r.corners, r.trusted].join(','))).join('\n'),
  };
}
