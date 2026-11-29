// The host's refusals of this page's commands, put where the operator who sent one sees them. One table, ROUTE, keyed by
// the command's type, or by type.action for sim (the simulator's actions); each route names a place: the Target's
// status line (stream, ranges), the top bar's chip (mode, pause, rate, the lease), the Disturb card, the Pitcher card (every other sim
// action), or the card of the command's type. The words are the host's, without the protocol's prefix. A refused mode
// is followed (the page takes the host's mode again). A refused stream is moot when this page is no longer in Stream
// (another page left it: its frame says so) or a mode was just refused (the first target after it): it is judged on
// the next frame, or LATE_MS on when no frame comes (paused).
const ROUTE = {
  stream: 'target', ranges: 'target', mode: 'mode', claim: 'lease', legs: 'legs', calrun: 'legs', cal: 'legs', stopScript: 'script', move: 'move', power: 'power', return: 'return', rally: 'rally', sim: 'pitch',
  'sim.pause': 'pause', 'sim.timescale': 'rate', 'sim.disturb': 'disturb', 'sim.undisturb': 'disturb', 'sim.stream': 'disturb',
};
// the place a refusal of command type re (and action) goes: a ROUTE name, or null (the Now panel)
export function route(re, action) {
  if (re == null) return null;
  return (action != null && ROUTE[`${re}.${action}`]) || ROUTE[re] || null;
}
// the host's words without the protocol prefix ("sim: …", "stopScript: …")
const PROTO = /^(stopScript|stream|mode|move|sim|power|ranges|claim|legs|cal|calrun|return|rally|script|disturb|undisturb|pause|timescale|preview|throw|drop|place)(\.\w+)?: /;
export const plain = (msg) => String(msg ?? '').replace(PROTO, '');

export function makeRefusals({ now, pose, move, script, catcher, returner, rallier, power, disturbs, modeAsked, bar, pause, mode }) {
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
    mode: (t) => { bar.say(t); now.alert(`mode refused: ${t}`); modeAsked.clear(); },
    pause: (t) => { bar.say(t); pause.failed(); },
    rate: (t) => { bar.say(t); bar.failedRate(); },
    lease: (t) => bar.say(t),
    legs: (t) => now.alert(t), // the legs' and calibration's commands: no card of their own on this page yet
    disturb: (t, a) => disturbs.failed(t, a),
    move: (t) => move.failed(t),
    script: (t, a) => script.failed(t, a),
    pitch: (t, a) => catcher.failed(t, a), // the Pitcher card (catch/view.js: its own actions only)
    power: (t) => power.failed(t),
    return: (t) => returner.failed(t),
    rally: (t) => rallier.failed(t),
  };
  function report(r) {
    if (r.re === 'mode') modeRefused = performance.now();
    const where = route(r.re, r.action), text = plain(r.message);
    if (where) to[where](text, r.action);
    else now.alert(text);
  }
  return {
    // one of this page's commands, by its type; a stream's is judged on the next frame (frame)
    refused(r) {
      if (r.re !== 'stream') { report(r); return; }
      lateStream = r;
      clearTimeout(lateTimer);
      lateTimer = setTimeout(judge, LATE_MS);
    },
    frame() { if (lateStream) judge(); }, // the mode is this frame's now
    forget() { lateStream = null; }, // a new session (hello): a stream refused before it is not its business
  };
}
