// The page's timing policy (Phase 3a): the one table of the page's waits. A timer the page starts takes its length from here; a new wait
// is a new entry with the reason it is that long. Phase 7 moves the page's other timers in.
export const policy = Object.freeze({
  inflight: Object.freeze({
    // a command the host's next frame shows (a mode, the pause, the timescale, a Run's frame) — past this it lapsed and the page shows the host's again
    ask: 2000,
    // a Go or a Run: the host certifies and plans before it moves (5–27 s, two certifications: docs/process/449-run-latency.md), with a margin
    planning: 120000,
    // a Stop or an E-stop pressed again while its previous press is unanswered and this young is one press (a held key or a click burst);
    // older, the press is sent: the host brakes again. 250 ms: a deliberate second press is never this quick, a burst is
    stopRepeat: 250,
    // a Reboot of a leg: the frame shows it booted (its angle known), else the host gives the leg this long to come back (host/safety/recover.py
    // TIMEOUT, 25 s, the whole recovery ladder). Shorter, a second press sends a second reboot while the first still boots.
    reboot: 25000,
  }),
});
