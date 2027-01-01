import { policy } from 'hwc/control/policy.js';
import { cmd } from './proto/cmd.js';

// Agreeing with the host on shared state (web/control/main.js): pure, no DOM.
//
// leader(): whose target this page draws. It leads while the host says the
// target is this page's (frame host.targetBy === hello.you), or for `ms`
// after it sent one (until the host has taken it); otherwise the host's
// target is drawn, whoever set it.
export function leader(ms = policy.sync.leader, now = () => performance.now()) {
  let me = null, sent = -Infinity;
  return {
    hello(you) {
      me = you;
      sent = -Infinity;
    },
    sent() {
      sent = now();
    },
    leads: (targetBy) => me !== null && (targetBy === me || now() - sent < ms), // none before hello
  };
}

// goalOf(): the pose the machine is on its way to, whoever sent it there (a Go of this page, a Park, a calibration's own move). In Stream the
// sliders are it; in Move they are a draft until Go, and the machine is on its way nowhere. A recording says its own.
export function goalOf(host, mode, sliders) {
  if (host.playback)
    return host.target;
  return host.move?.to ?? (mode === 'stream' ? sliders : host.target);
}

// adopter(): when the host's target becomes the sliders' (Stream and Move),
// so that changing mode moves nothing. Entering a slider mode sends no
// target: the sliders take the host's own, as the first frame in that mode
// carries it (host.target: where the host holds, or where a stream's way
// into the motion space ends), unless this page has sent one since it
// entered (sent()). After that, they take the host's target each time it
// changes while another page's (host.target or host.targetBy differ from
// what was last read while this page did not lead; targetBy neither null nor
// this page): an event, not a state, so a target another page set long ago,
// or this page's own under its old id before a reconnect, never pins the
// sliders, and one set while this page led is taken once it no longer does.
// So a slider this page touches next starts from where the machine is going.
// see(host, mine) -> the pose to adopt, or null; mine: this page leads.
// Called on every frame in a slider mode.
export function adopter() {
  let want = null, sent = false, seen = null; // seen: the target and whose, as last read
  const keyOf = (host) => JSON.stringify([host.target, host.targetBy]);
  return {
    enter(mode) {
      want = mode;
      sent = false;
    },
    drop() {
      want = null;
    },
    sent() {
      sent = true;
    },
    see(host, mine) {
      if (want !== null) {
        if (host.mode !== want)
          return null; // frames from before the host took the mode
        want = null;
        seen = keyOf(host);
        return sent ? null : host.target;
      }
      if (mine)
        return null; // leading: the sliders are the target (seen kept: what changed meanwhile is taken later)
      const key = keyOf(host), changed = key !== seen;
      seen = key;
      return changed && host.targetBy != null ? host.target : null;
    },
  };
}

// machine(): a machine built anew under the page (another ball, a reset) against the same one running on:
// see(frame) -> true on the first frame of a new one — its kind differs from the last frame's, or its
// clock went back (catch/view.js tells a new plant the same way), or restarted() said so (a restart after a
// failure is announced: error.restarted). The host does not announce the others; the new machine is at pose 0
// with nobody's target, whatever this page told the old one.
export function machine() {
  let kind = null, t = -Infinity, announced = false;
  return {
    see(f) {
      const fresh = announced || (kind !== null && (f.sim.kind !== kind || f.t < t));
      kind = f.sim.kind;
      t = f.t;
      announced = false;
      return fresh;
    },
    restarted() {
      announced = true;
    },
    forget() {
      kind = null;
      t = -Infinity;
      announced = false;
    }, // a new session's hello: its first frame is not "a new machine"
  };
}

// paused(): a ranges ask made while the session was paused (the host refuses
// it then): mark() on one, take() at Resume -> whether to ask the walls (once).
// The target itself is told on Resume by target.js (retell) when the page leads.
export function paused() {
  let dirty = false;
  return { mark() {
    dirty = true;
  }, take() {
    const d = dirty;
    dirty = false;
    return d;
  } };
}

// askRanges(o): the host's walls for the pose the sliders hold (main.js onAsk, from band.js). Asked only in a slider mode, on a live link,
// where the host has the ranges verb. A paused session refuses the ask, so it is marked for Resume (paused().take) and nothing is sent.
// Returns whether it was sent.
export function askRanges({ slider, up, hasRanges, isPaused, wanted, send, pose, box, onRefused }) {
  if (!slider || !up || !hasRanges)
    return false;
  if (isPaused) {
    wanted.mark();
    return false;
  }
  return cmd.run(send, 'ranges', null, { pose, box }, onRefused);
}
