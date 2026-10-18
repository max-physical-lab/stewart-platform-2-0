// Agreeing with the host on shared state (control/main.js): pure, no DOM.
//
// pending(): a value this page asked the host to change (the mode, the
// timescale). The page shows what it asked for until the host's frames
// carry it — frames sent before the host took the command still carry the
// old one — or until `ms` pass (the host refused it; the refusal says why).
// see(frame's value) -> the value to show.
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
// into the motion space ends). After that, they take the host's target
// whenever another page set it (host.targetBy neither null nor this page),
// so a slider this page touches next starts from where the machine is going.
// see(host, mine) -> the pose to adopt, or null; mine: this page leads.
export function adopter() {
  let want = null;
  return {
    enter(mode) { want = mode; },
    drop() { want = null; },
    see(host, mine) {
      if (want !== null) {
        if (host.mode !== want) return null; // frames from before the host took the mode
        want = null;
        return host.target;
      }
      return !mine && host.targetBy != null ? host.target : null;
    },
  };
}
