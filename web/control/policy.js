// The page's timing policy: the one table of the page's time constants. A wait the page starts (a timer, a poll, a hold, a settle, a
// window of data) takes its length from here; a new wait is a new entry with the reason it is that long. Units: ms unless the name says s.
// tests/control_timing_ast.test.mjs fails a literal delay or a timing constant anywhere else in web/control.
// The page's timers. policy.js is the only module that calls the timer globals (tests/control_timing_ast.test.mjs bans them elsewhere), so every
// wait the page starts is a policy call: policy.after(fn, ms) runs fn once; policy.every(fn, ms) runs it at a period; both return a handle, and
// policy.clear(handle) cancels either. The length is a policy entry (or a value computed from one, such as a remaining wait).
// unref: in Node (the tests) a timer never holds the process open; in a browser it is absent, so this is a no-op there.
function after(fn, ms) { const id = setTimeout(fn, ms); /** @type {any} */ (id)?.unref?.(); return id; }
function every(fn, ms) { const id = setInterval(fn, ms); /** @type {any} */ (id)?.unref?.(); return id; }
function clear(id) { if (id == null || id === 0) return; clearTimeout(id); clearInterval(id); }

export const policy = Object.freeze({
  // the disturb gesture: the hold that charges a full hit (s), the twist's loop length (s), and a tap's ring fade (ms)
  disturb: Object.freeze({ chargeS: 1.2, loopS: 20, pulseMs: 450 }),
  // the script card's loop: held this long (s) after the script's end before it runs again
  script: Object.freeze({ loopRestS: 0.5 }),
  // a recording played back in place (web/control/playback/): the speeds the menu offers, a jump's length (s), and the history a seek refills the time charts with (frames, at most)
  playback: Object.freeze({ speeds: Object.freeze([0.25, 0.5, 1, 2, 4]), jumpS: 5, backfill: 120 }),
  // the routines page: a form edit is compiled once the hands rest this long (ms; the host compiles in a thread of its own and a newer ask replaces one that waits)
  routines: Object.freeze({ compileDebounce: 400 }),
  // the trail of a thrown ball: the path kept (s)
  trail: Object.freeze({ spanS: 1 }),
  // the drag sheet: a release faster than this (px/ms) goes one detent on
  sheet: Object.freeze({ flickPxPerMs: 0.6 }),
  inflight: Object.freeze({
    // a command the host's next frame shows (a mode, the pause, the timescale, a Run's frame) — past this it lapsed and the page shows the host's again
    ask: 2000,
    // a Go or a Run: the host certifies and plans before it moves (5–27 s, two certifications: docs/process/449-run-latency.md), with a margin
    planning: 120000,
    // a routines compile with no word from the host: its walk's progress (a word per percent) restarts the count (web/routines), and the host gives up on a worker
    // silent COMPILE_S (120 s, host/served/realroutines.py); a newer ask may wait for the one under way first (single-flight): two silences, with a margin
    compile: 250000,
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
  // until the next), the desk's toast for TOAST. Each is the length the operator needs to read one line. ARM: the two-press window (= hwc ui's ARM_MS, pinned equal by tests/control_timing_ast.test.mjs).
  notice: Object.freeze({ say: 4000, alarm: 8000, toast: 2600, arm: 3000 }),
  // the desk's relayout: a queued arrangement waits this long when the last one left a clash (a late relayout), else runs as a task (0)
  desk: Object.freeze({ relayout: 250, coalesce: 0 }),
  // the lease: the page's renewal period before the host says it (hello.leaseRenewS, in s), and the renewal tick: a quarter of the interval,
  // so a renewal due between two ticks is at most a quarter late
  lease: Object.freeze({ renew: 1000, ticksPerRenewal: 4, renewDefaultS: 1 }),
  // the hub switcher's poll of /api/hubs: each machine's hub answers now or not; settle: a kept ?hub='s check at load is given up after
  // this (/api/hubs asks each hub for up to 1 s, host/tools/hubs.py TIMEOUT_S), the tab then on its own hub (hubtarget.js)
  hub: Object.freeze({ poll: 3000, settle: 2000 }),
  // the start-up loader's redraw poll, and the stall cue (no progress for this long while a stage is active)
  loader: Object.freeze({ poll: 500 }),
  // a cold load of felix's page from oscar (2026-10-19, docs/process 272): the stages' durations in ms, the weights of the total (startup.js STAGES):
  // the page's code 0.45 s (cold CDN 2.2 s), the files 2.8 s (15.8 MB gzipped, the first request compresses ~1 s), the host's cold build
  // 3.0 s (after a deploy or restart; a reload finds it built: 0.04 s); the rest as measured
  startup: Object.freeze({ stall: 15000, stage: Object.freeze({ code: 450, download: 2800, parse: 50, scene: 130, host: 3000, ui: 60, frame: 100 }) }),
  // the calibration panel's poll of the vision reads; the reads while the host is busy (its progress) at their faster pace; the revoke of a
  // download's object URL (0: after the download started); the live measure's gap in s (Live measures every ~1 s; rows further apart are separate)
  calibrate: Object.freeze({ poll: 1500, fast: 250, revoke: 0, liveGapS: 5, minSpanS: 60 }),
  // the aim preview: asked at most this often while a slider moves (the host solves it: ~10–300 ms)
  pitcher: Object.freeze({ preview: 120 }),
  // an adopted target asks for its walls once it has rested this long
  pose: Object.freeze({ adopt: 250 }),
  // a stream refusal with no frame after it (paused): judged anyway
  refusals: Object.freeze({ late: 300 }),
  // the target's question: at most one every gap (≤ 30 Hz); a question's deadline (both its tries, verdict.js)
  target: Object.freeze({ gap: 1000 / 30 }),
  verdict: Object.freeze({ timeout: 5000 }),
  // the gesture: the host stream at most every send, repeated every beat while the hand rests (the host's TTL is 1 s); the hand's window
  gesture: Object.freeze({ send: 33, beat: 200, window: 2500 }),
  // a moving model is shot at most every this (every other frame at 60 Hz)
  eyeview: Object.freeze({ shot: 29 }),
  // a real machine's camera stream (panels/livecam.js): no frame for stall ms is a stopped stream (camd's cap is 5 fps); a stream that
  // could not be had or stopped is asked for again every retry ms
  camera: Object.freeze({ retry: 2000, stall: 3000 }),
  // a key held this long is borrowed, not chosen; a hover is redrawn at most this often
  pointer: Object.freeze({ hold: 350, hover: 50 }),
  // the drop's settle (dragmath settler: the host's target once it has stopped changing for this long) and the leader's grace (sync.js)
  drag: Object.freeze({ settle: 300 }),
  sync: Object.freeze({ leader: 500 }),
  // the chart: an auto scale stays bigger than needed for hold s before it shrinks; the playout's arrival window s and its delay cap s
  // the WINDOW slider's span range (s, log scale), the history kept (SPAN_MAX)
  chart: Object.freeze({ holdS: 1, spanMinS: 1, spanMaxS: 60, feedSpanS: 6 }),
  playout: Object.freeze({ windowS: 3, maxDelayS: 0.25, easeRatePerS: 0.01 }),
  // the timer calls: the one place the page's waits are started and cancelled
  after, every, clear,
});
