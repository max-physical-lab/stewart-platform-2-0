// The MODE section's pills from the host: which modes there are (hello.modes: the host's registry,
// host/contract/modereg.py) and which may run now (hello.readiness, then a {type: 'readiness'} message each time the host's
// document changes: host/served/readypush.py). A mode that may not is disabled, its title the host's words
// for what it misses, verbatim; the page decides none of it.

// hello -> [[name, label, summary, group]] (console.js makeConsole's modes), in the host's order
export const modeList = (hello) => (hello?.modes ?? []).map((m) => [m.name, m.label, m.summary, m.group]);

// readiness ({rev, kind, rig, modes: {name: {ok, missing: [{code, why, hint}]}}}), name -> {ok, missing, why}
// (why: the missing words joined; null when ok). A mode the document does not name may not run.
export function gate(readiness, name) {
  const m = readiness?.modes?.[name];
  if (!m)
    return { ok: false, missing: [], why: `${name}: not on this machine` };
  const missing = m.missing ?? [];
  return { ok: !!m.ok, missing, why: m.ok ? null : missing.map((x) => x.why).join('; ') || 'not ready' };
}

// the bar's pills locked: each mode's reason from the page's one gate (gate/gate.js), which reads its readiness last
export function lockModes(bar, why) {
  bar.lock((name) => why(`mode:${name}`)); // gate/gate.js: the mode's row (lease, power, pause, link), then its readiness
}

// the document a hello carries, adopted as it is (not newer): a new session's revisions start again, so a lower rev replaces the stale one
export const adoptHello = (hello) => hello?.readiness ?? null;

// the newer of two readiness documents (a message may come before or after a hello's)
export const newer = (a, b) => (!a || (b && (b.rev ?? 0) >= (a.rev ?? 0)) ? b : a);
