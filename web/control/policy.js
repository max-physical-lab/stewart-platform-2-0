// The page's timing policy (Phase 3a): the one table of the page's waits. A timer the page starts takes its length from here; a new wait
// is a new entry with the reason it is that long. Phase 7 moves the page's other timers in.
export const policy = Object.freeze({
  inflight: Object.freeze({
    // a command the host's next frame shows (a mode, the pause, the timescale, a Run's frame) — past this it lapsed and the page shows the host's again
    ask: 2000,
    // a Go or a Run: the host certifies and plans before it moves (5–27 s, two certifications: docs/process/449-run-latency.md), with a margin
    planning: 120000,
  }),
});
