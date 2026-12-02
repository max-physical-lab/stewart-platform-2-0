// The page's reader of the host's `certifying` (host/served/realframe.py `_planning`; host/safety/certify.py Watch.state): what a command
// is being certified and planned as, while the host works on it: {kind, name, stage?, percent?}, the kinds move | script | record | balance.
// Run (script, record) and Go (move) read it here, so every planning line says the same thing.
/** The frame's certifying when its kind is one of `kinds` (a kind or an array of kinds), else null. */
export function certifyingOf(f, kinds) {
  const c = f?.host?.certifying ?? null;
  if (c == null) return null;
  return (Array.isArray(kinds) ? kinds : [kinds]).includes(c.kind) ? c : null;
}

/** A busy label while a command is certified: the percent when the host measures it, else the stage the host names, else none. */
export function planningLabel(c) {
  if (c?.percent != null) return `planning… ${c.percent} %`;
  if (c?.stage) return `planning… ${c.stage}`;
  return 'planning…';
}
