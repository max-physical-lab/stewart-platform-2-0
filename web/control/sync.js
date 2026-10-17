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
