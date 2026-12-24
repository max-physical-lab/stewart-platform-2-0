// The page's reader of the host's `certifying` (host/served/realframe.py `_planning`; host/safety/certify.py Watch.state): what a command
// is being certified and planned as, while the host works on it: {kind, name, stage?, percent?}, the kinds move | script | record | balance | stream.
// Go (move) reads it here (a routine's Run certifies nothing: it was compiled).
/** The frame's certifying when its kind is one of `kinds` (a kind or an array of kinds), else null. */
export function certifyingOf(f, kinds) {
  const c = f?.host?.certifying ?? null;
  if (c == null)
    return null;
  return (Array.isArray(kinds) ? kinds : [kinds]).includes(c.kind) ? c : null;
}
