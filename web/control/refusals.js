import { cmd } from './proto/cmd.js';
import { inflight } from './proto/inflight.js';
// The host's refusals of this page's commands, put where the operator who sent one sees them. The host answers each with its verb row's
// `widget` (host/contract/verbs.py refusal) and the command's type (and action, for sim): the place comes from the widget's prefix first (power.* →
// the Power card, move.* → the Move card …), else from ROUTE, keyed by the type or type.action. The words are the host's, as sent (it
// strips the command's own prefix). A refused mode is followed (the page takes the host's mode again). A refused stream is moot when this
// page is no longer in Stream (another page left it: its frame says so) or a mode was just refused (the first target after it): it is
// judged on the next frame, or LATE_MS on when no frame comes (paused).
const ROUTE = {
  stream: 'target', ranges: 'target', mode: 'mode', claim: 'lease', legs: 'legs', calrun: 'legs', cal: 'legs', script: 'script', stopScript: 'script', move: 'move', power: 'power', sim: 'pitch',
  'sim.pause': 'pause', 'sim.timescale': 'rate', 'sim.disturb': 'disturb', 'sim.undisturb': 'disturb', 'sim.stream': 'disturb',
};
// a verb row's widget prefix → the place (the widget names what the operator pressed; its prefix is the card it sits on)
const WIDGET = { power: 'power', move: 'move', script: 'script', target: 'target', lease: 'lease' };
// the place a refusal of command type re (and action, and the row's widget) goes: a ROUTE name, or null (the Now panel)
export function route(re, action, widget) {
  if (re == null) return null;
  const byWidget = widget ? WIDGET[String(widget).split('.')[0]] : undefined;
  if (byWidget) return byWidget;
  return (action != null && ROUTE[`${re}.${action}`]) || ROUTE[re] || null;
}

export function makeRefusals({ now, pose, move, script, catcher, power, disturbs, bar, pause, mode }) {
  const LATE_MS = 300; // no frame comes (paused): judged anyway
  let modeRefused = -Infinity; // when the host last refused a mode (its first stream target is refused after it)
  let lateStream = null, lateTimer = 0; // a stream refusal, judged by the frame after it (or LATE_MS on)
  const judge = () => {
    clearTimeout(lateTimer);
    const r = lateStream;
    lateStream = null;
    if (r && mode() === 'stream' && performance.now() - modeRefused >= 1000) report(r);
  };
  const to = { // the place -> how it shows the words
    target: (t) => pose.failed(t),
    // the pill's reason, and the Now panel's (the chip fades in seconds; a mode refused after its way in was certified
    // comes when the operator may have looked away); follow the host's mode again
    mode: (t) => { bar.say(t); now.alert(`mode refused: ${t}`); }, // the page shows the host's mode again (its frame)
    pause: (t) => { bar.say(t); pause.failed(); },
    rate: (t) => bar.say(t),
    lease: (t) => bar.say(t),
    legs: (t) => now.alert(t), // the legs' and calibration's commands: no card of their own on this page yet
    disturb: (t, a) => disturbs.failed(t, a),
    move: (t) => move.failed(t),
    script: (t, a) => script.failed(t, a),
    pitch: (t, a) => catcher.failed(t, a), // the Pitcher card (catch/view.js: its own actions only)
    power: (t) => power.failed(t),
  };
  function report(r) {
    if (r.re === 'mode') modeRefused = performance.now();
    const where = route(r.re, r.action, r.widget), text = String(r.message ?? '');
    if (where) to[where](text, r.action);
    else now.alert(text);
  }
  const api = {
    // one of this page's commands, by its type; a stream's is judged on the next frame (frame)
    refused(r) {
      inflight.refuse(r.re, r.action); // the command's wait ends (proto/inflight.js), whichever place shows the words
      if (r.re !== 'stream') { report(r); return; }
      lateStream = r;
      clearTimeout(lateTimer);
      lateTimer = setTimeout(judge, LATE_MS);
    },
    frame() { if (lateStream) judge(); }, // the mode is this frame's now
    forget() { lateStream = null; }, // a new session (hello): a stream refused before it is not its business
  };
  cmd.setRefusalSink((r) => api.refused(r)); // the page's refusal path for a command with no onRefused of its own (proto/cmd.js)
  return api;
}
