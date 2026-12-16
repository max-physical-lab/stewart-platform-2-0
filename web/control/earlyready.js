// The page's readiness routing across the boot (start.js): a push that comes before the panels exist is kept (the newest, by `newer`)
// and given to them once they are built; with the panels up a push goes straight to them. A new session's hello drops the old session's
// kept push. Balance is locked 'Enable it first' with the power on if a boot-window push is lost, so every decision is here, not inline.
import { newer } from './modebar.js';

export function readinessRouter() {
  let ui = null, latest = null;
  return {
    hello() {
      latest = null;
    }, // a new session: an earlier session's push is not replayed
    push(r) {
      if (ui)
      ui.readiness(r); else
      latest = newer(latest, r);
    }, // the panels up: direct; before: kept
    built(panels) {
      ui = panels;
      if (latest)
      panels.readiness(latest);
      latest = null;
    }, // the panels exist: the kept push is applied to them
  };
}
