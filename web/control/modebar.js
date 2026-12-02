// The MODE section's pills from the host: which modes there are (hello.modes: the host's registry,
// host/contract/modereg.py) and which may run now (hello.readiness, then a {type: 'readiness'} message each time the host's
// document changes: host/served/realframe.py readiness_push). A mode that may not is disabled, its title the host's words
// for what it misses, verbatim; the page decides none of it.

// hello -> [[name, label, summary, group]] (console.js makeConsole's modes), in the host's order
export const modeList = (hello) => (hello?.modes ?? []).map((m) => [m.name, m.label, m.summary, m.group]);

// readiness ({rev, kind, rig, modes: {name: {ok, missing: [{code, why, hint}]}}}), name -> {ok, missing, why}
// (why: the missing words joined; null when ok). A mode the document does not name may not run.
export function gate(readiness, name) {
  const m = readiness?.modes?.[name];
  if (!m) return { ok: false, missing: [], why: `${name}: not on this machine` };
  const missing = m.missing ?? [];
  return { ok: !!m.ok, missing, why: m.ok ? null : missing.map((x) => x.why).join('; ') || 'not ready' };
}

// the bar's pills locked: why (the page's gate: no link, paused, another page drives) first, else each mode's readiness
export function lockModes(bar, readiness, why) {
  bar.lock((name) => why ?? gate(readiness, name).why);
}

// the newer of two readiness documents (a message may come before or after a hello's)
export const newer = (a, b) => (!a || (b && (b.rev ?? 0) >= (a.rev ?? 0)) ? b : a);
