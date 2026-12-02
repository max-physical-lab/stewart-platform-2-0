// The desk check of the real-browser smoke (smoke.mjs step 4), pure: no DOM, so node --test can pin it (deskcheck.test.mjs).
// A desk window (a registry window with a layout) is either shown, or hidden for a reason the page's own menu states (library.js):
//   a row that waits says `waits: <why>` (class na: its panel does not want it now: show(v, why)),
//   a row taken off the desk is off (aria-pressed false),
//   a window the rig does not offer has no row (or a hidden one).
// Not allowed: a hidden window with no such reason (on the desk, wanted, not shown); a default window the panel wants that is not shown.
// desk: [{id, title, present, shown}] from the page; rows: [{name, pressed, na, wait, hidden}] from the menu's .libitem buttons;
// defaults: the registry's default ids (library.default). Returns the per-window table and the problems (empty = pass).
export function classifyDesk(desk, rows, defaults) {
  const table = [];
  const problems = [];
  for (const d of desk) {
    if (!d.present) {
      problems.push(`${d.id}: not on the page`);
      table.push({ id: d.id, shown: false, reason: 'missing from the page' });
      continue;
    }
    const row = d.title == null ? null : rows.find((r) => !r.hidden && r.name === d.title) ?? null;
    if (d.shown) {
      table.push({ id: d.id, shown: true, reason: 'shown' });
      continue;
    }
    let reason = null;
    if (!row) reason = 'not offered for this rig (no menu row)';
    else if (row.na) reason = `waits: ${row.wait || 'its mode'}`;
    else if (!row.pressed) reason = 'off the desk (taken off in the menu)';
    if (reason == null) problems.push(`${d.id}: hidden with no reason (on the desk and wanted by its panel)`);
    if (reason != null && defaults.includes(d.id) && row && !row.na) problems.push(`${d.id}: a default window its panel wants is not shown (${reason})`);
    table.push({ id: d.id, shown: false, reason: reason ?? 'HIDDEN WITHOUT REASON' });
  }
  return { table, problems };
}

// One line per window for the PASS line and the record: `id ✓` or `id: reason`.
export const summarize = (table) => table.map((t) => (t.shown ? `${t.id} shown` : `${t.id} hidden (${t.reason})`)).join('; ');
