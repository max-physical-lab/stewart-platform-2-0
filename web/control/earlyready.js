// The readiness the host pushes while the page boots (start.js: the panels do not exist yet). It keeps the newest document and hands
// it to the panels once they are built (flush), so a push that came in the boot window is not lost (Balance would stay locked 'Enable it
// first' until the next change). A new session's hello drops the old session's pushes (hello). `newer` decides: a message may come
// before or after the hello's document, and an older revision never wins.
import { newer } from './modebar.js';

export function earlyReadiness() {
  let latest = null;
  return {
    hello() { latest = null; },
    push(r) { latest = newer(latest, r); },
    flush(ui) { if (latest) ui.readiness(latest); latest = null; },
  };
}
