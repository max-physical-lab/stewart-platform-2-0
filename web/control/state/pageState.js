// The page's one shared state (Phase 5): what the windows read and the gate decides on. A window's own state stays in its
// module; a value every window reads lives here, and nothing else is shared between modules (no `let` closure variables in web/control/main.js).
//
// Fields (FIELDS): mode (the mode the page shows, null before the hello), power ('on' | 'off' | 'stopped' | …: hello.power, then the
// frame's host.power), lease (who else drives: lease.js view().lead, null when this page may), paused (the simulation as the page
// shows it: pause.js), link (the line is up: web/control/link.js), ready (hello.readiness, then the readiness pushes), hello (the last hello),
// session (the count of hellos: a subscriber on it hears every session, equal or not), playback (the run being played back in place, or null: the gate
// locks everything but a stop and the data verbs while it is set), calibrating (the host's calibration job runs), held (why the host refuses every motion, in the page's words, or null).
//
// Writers are the named setters below, one field each; subscribe(select, cb) calls cb(value, previous) when select(state)
// changes (Object.is per field for an object value; no call on a set that leaves the value as it was). No DOM, no timers.
// The gate (web/control/main.js) is the first subscriber: its locks are re-applied when a fact it reads changes, not on every frame.

export const FIELDS = Object.freeze(['mode', 'power', 'lease', 'paused', 'link', 'ready', 'hello', 'session', 'playback', 'calibrating', 'held']);

// two selected values are the same when they are the same value, or objects with the same fields (Object.is each)
const same = (a, b) => {
  if (Object.is(a, b))
    return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object' || Array.isArray(a) !== Array.isArray(b))
    return false;
  const ka = Object.keys(a);
  return ka.length === Object.keys(b).length && ka.every((k) => Object.hasOwn(b, k) && Object.is(a[k], b[k]));
};

/** @param {Partial<Record<(typeof FIELDS)[number], any>>} init */
export function createPageState(init = {}) {
  let state = { mode: null, power: 'unknown', lease: null, paused: false, link: false, ready: null, hello: null, session: 0, playback: null, calibrating: false, held: null, ...init };
  const subs = [];
  // set(patch): the fields that change; the subscribers whose selected value changed are called after the write
  const set = (patch) => {
    const next = { ...state, ...patch };
    if (FIELDS.every((k) => Object.is(next[k], state[k])))
      return;
    state = next;
    for (const sub of [...subs])
      sub.check();
  };
  return {
    get: () => state,
    set,
    /** select(state) → value; cb(value, previous) when it changes. -> unsubscribe */
    subscribe(select, cb) {
      let last = select(state);
      const sub = { check() {
        const v = select(state);
        if (same(v, last))
        return;
        const prev = last;
        last = v;
        cb(v, prev);
      } };
      subs.push(sub);
      return () => {
        subs.splice(subs.indexOf(sub), 1);
      };
    },
    // the named setters: one field each
    setMode: (mode) => set({ mode }),
    setPower: (power) => set({ power }),
    setLease: (lease) => set({ lease }),
    setPaused: (paused) => set({ paused }),
    setLink: (link) => set({ link }),
    setPlayback: (playback) => set({ playback }), // the run being played back in place (its name), or null
    setCalibrating: (calibrating) => set({ calibrating }),
    setHeld: (held) => set({ held }),
    setReady: (ready) => set({ ready }),
    // a session's hello: its message, and the count of sessions (a session is a change even when its message equals the last)
    setHello: (hello) => set({ hello, session: state.session + 1 }),
  };
}
