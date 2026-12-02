// The page's timing policy (Phase 3a): the one table of the page's waits. A timer the page starts takes its length from here; a new wait
// is a new entry with the reason it is that long. Phase 7 moves the page's other timers in.
export const policy = Object.freeze({
  inflight: Object.freeze({
    // a command the host's next frame shows (a mode, the pause, the timescale, a Run's frame) — past this it lapsed and the page shows the host's again
    ask: 2000,
    // a Go or a Run: the host certifies and plans before it moves (5–27 s, two certifications: docs/process/449-run-latency.md), with a margin
    planning: 120000,
    // a Stop or an E-stop pressed again while its previous press is still unanswered and under this age is the same press (a held key or
    // a click burst: not sent twice). Otherwise it is sent: the host answered (a Stop with no script is shown by the next frame, so an idle
    // page sends at frame rate), or the age has passed (the host brakes again). 250 ms: a deliberate second press is never this quick
    stopRepeat: 250,
    // a Reboot of a leg: the frame shows it booted (its angle known), else the host gives the leg up after its TIMEOUT (host/safety/recover.py,
    // 25 s, the whole recovery ladder; tests/host_timeouts.json). The page counts from its send, the host from the receipt, so this waits the
    // host's TIMEOUT plus 2 s for the link: the give-up arrives before the page lapses. Shorter, a second press sends a second reboot while the first still boots.
    reboot: 27000,
  }),
  // the notice timings (notice/index.js): how long a transient message holds. A refusal's words say for SAY, a Now alarm for ALARM (a sticky one's
  // until the next), the desk's toast for TOAST. Each is the length the operator needs to read one line.
  notice: Object.freeze({ say: 4000, alarm: 8000, toast: 2600, arm: 3000 }),
});
