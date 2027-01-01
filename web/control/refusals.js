import { cmd } from './proto/cmd.js';
import { policy } from 'hwc/control/policy.js';
import { inflight } from './proto/inflight.js';
import { confirmOf, keyOf } from './proto/confirm.js';
const isStop = (re, action) => confirmOf(keyOf(re, action)).stop === true; // a Stop (E-stop, Script Stop): its refusal is its cue
import { ownerIndex, routeIn } from 'hwc/control/window/defineWindow.js';
import { WINDOWS } from './plan.js';
const OWNERS = ownerIndex(WINDOWS);
export const route = (re, action, widget) => routeIn(OWNERS, re, action, widget);
// The host's refusals of this page's commands, put where the operator who sent one sees them: the window that owns the command
// (plan.js WINDOWS owns: by the verb row's widget prefix first, then type.action, then type; `route`). The owner's `refused(text, action, type)`
// shows the words (plain ones: web/control/plain.js made them where the refusal came in); a command no window owns goes to the Machine window (`fallback`).
// A refused mode is followed (the page takes the host's mode again). A refused stream is moot when this page is no longer in Stream
// (another page left it: its frame says so) or a mode was just refused (the first target after it): it is judged on the next frame, or
// policy.refusals.late on when no frame comes (paused).
// windows: Map id → window (defineWindow); fallback(text): the Machine window's line; mode(): this page's mode; shown(id): the window is on the
// desk and its panel wants it. A refusal of a window that is not shown is said there as well: the owner records it too (for when it shows).
export function makeRefusals({ windows, fallback, mode, shown = (/** @type {string} */ _id) => true }) {
  let modeRefused = -Infinity; // when the host last refused a mode (its first stream target is refused after it)
  let lateStream = null, lateTimer = 0; // a stream refusal, judged by the frame after it (or policy.refusals.late on)
  const judge = () => {
    policy.clear(lateTimer);
    const r = lateStream;
    lateStream = null;
    if (r && mode() === 'stream' && performance.now() - modeRefused >= 1000)
      report(r);
  };
  function report(r) {
    if (r.re === 'mode')
      modeRefused = performance.now();
    const id = route(r.re, r.action, r.widget), text = String(r.message ?? ''), owner = id ? windows.get(id) : null;
    if (owner)
      owner.refused(text, r.action, r.re);
    if (!owner || !shown(id))
      fallback(text);
  }
  const api = {
    // one of this page's commands, by its type; a stream's is judged on the next frame (frame)
    refused(r) {
      inflight.refuse(r.re, r.action, r.ask, String(r.message ?? '')); // the ask it names ends (proto/inflight.js), whichever place shows the words
      if (isStop(r.re, r.action ?? null))
        return; // a Stop's refusal is its sticky cue (stopcue.js), not a line: said once
      if (r.re !== 'stream') {
        report(r);
        return;
      }
      lateStream = r;
      policy.clear(lateTimer);
      lateTimer = policy.after(judge, policy.refusals.late);
    },
    frame() {
      if (lateStream)
      judge();
    }, // the mode is this frame's now
    forget() {
      lateStream = null;
    }, // a new session (hello): a stream refused before it is not its business
  };
  cmd.setRefusalSink((r) => api.refused(r)); // the page's refusal path for a command with no onRefused of its own (proto/cmd.js)
  return api;
}

// The top bar's own refusals (it owns the mode, the claim, the rate, the pause: registry `console`): one announcement path each. A refused
// mode is said on the Machine window only (one assertive line that says why the mode did not change); the bar keeps the mode's state, polite, by its lock.
// Any other refusal is said on the bar's own line, and a refused pause is shown by the pause control.
export function consoleRefusal({ say, alert, pauseFailed }) {
  return (/** @type {string} */ t, /** @type {string | null} */ a, /** @type {string | null} */ re) => {
    if (re === 'mode') {
      alert(t);
      return;
    }
    say(t);
    if (a === 'pause')
      pauseFailed();
  };
}
