// Agreeing with the host on shared state (control/main.js): pure, no DOM.
//
// pending(): a value this page asked the host to change (the mode, the
// timescale). The page shows what it asked for until the host's frames
// carry it — frames sent before the host took the command still carry the
// old one — or until `ms` pass (the host refused it; the refusal says why).
// see(frame's value) -> the value to show.
// Whether a change of the Target is streamed by onPose (main.js): in Stream, the user's — not the host's own
// target (adopted), nor one the caller sent itself (sent: the plate drag (drag.js):
// in Stream the drag streams every pointer pose itself, unconditionally; a late answer must not stream an
// older pose after a newer one). Pure (tests/control_sync.test.mjs).
export const streamed = (mode, { adopted = false, sent = false } = {}) => mode === 'stream' && !adopted && !sent;

export function pending(ms = 2000, now = () => performance.now()) {
  let want = null, t = 0;
  return {
    ask(v) { want = v; t = now(); },
    see(v) {
      if (want !== null && (v === want || now() - t > ms)) want = null;
      return want ?? v;
    },
    clear() { want = null; },
  };
}

// leader(): whose target this page draws. It leads while the host says the
// target is this page's (frame host.targetBy === hello.you), or for `ms`
// after it sent one (until the host has taken it); otherwise the host's
// target is drawn, whoever set it.
export function leader(ms = 500, now = () => performance.now()) {
  let me = null, sent = -Infinity;
  return {
    hello(you) { me = you; sent = -Infinity; },
    sent() { sent = now(); },
    leads: (targetBy) => me !== null && (targetBy === me || now() - sent < ms), // none before hello
  };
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
    enter(mode) { want = mode; sent = false; },
    drop() { want = null; },
    sent() { sent = true; },
    see(host, mine) {
      if (want !== null) {
        if (host.mode !== want) return null; // frames from before the host took the mode
        want = null;
        seen = keyOf(host);
        return sent ? null : host.target;
      }
      if (mine) return null; // leading: the sliders are the target (seen kept: what changed meanwhile is taken later)
      const key = keyOf(host), changed = key !== seen;
      seen = key;
      return changed && host.targetBy != null ? host.target : null;
    },
  };
}

// paused(): what this page wanted while the session was paused (the host
// refuses a target and a ranges ask then): mark() on such an input, take() at
// Resume -> whether to send the sliders' target and ask their walls (once).
// A drag made while paused was dropped on Resume when this page did not lead.
export function paused() {
  let dirty = false;
  return { mark() { dirty = true; }, take() { const d = dirty; dirty = false; return d; } };
}
