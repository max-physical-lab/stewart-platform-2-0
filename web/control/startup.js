// The control page's startup, stage by stage (loader.js draws it): what is
// loading, from the signals themselves, never guessed or animated. Stages run
// in order or side by side (the host's line opens while the files download);
// each is pending, active, done or failed, and moves only as its signal does:
// bytes over the files' sizes (bytes(): ../fetchbytes.js), steps over steps
// (steps(): the host's build, host/warming.py), else nothing until it ends.
// note() is progress without a fraction (a page file arrived), wait() a word
// that is none (the host not reachable yet: retrying). The total is the
// stages' fractions weighted by their durations measured on felix (STAGES),
// and never goes back (a host build that restarts counts its steps again).
// Stalled: active stages and no progress for STALL_MS.

export const STALL_MS = 15000;
// [id, label, weight: ms measured on felix from oscar, cold (no cache), docs/process 271]
export const STAGES = [
  ['code', 'page code', 400],
  ['download', 'model + rig', 1700],
  ['parse', 'parsing the model', 100],
  ['scene', 'building the scene', 300],
  ['host', 'live session', 300],
  ['ui', 'building the panels', 200],
  ['frame', 'first frame', 300],
];

export function makeStartup({ stages = STAGES, now = () => performance.now(), stallMs = STALL_MS } = {}) {
  const all = stages.map(([id, label, weight]) => ({ id, label, weight, state: 'pending', frac: 0, detail: '',
    t0: null, t1: null }));
  const byId = new Map(all.map((s) => [s.id, s]));
  let shown = 0, error = null, moved = now();
  const get = (id) => {
    const s = byId.get(id);
    if (!s) throw new Error(`startup stage ${id}: one of ${[...byId.keys()]}`);
    return s;
  };
  const live = (s) => s.state === 'pending' || s.state === 'active';
  function touch(s, detail, at = now()) { // progress on s (begun at `at`, if it was not)
    if (!live(s)) return false;
    if (s.state === 'pending') { s.state = 'active'; s.t0 = at; }
    if (detail !== undefined) s.detail = detail;
    moved = now();
    return true;
  }
  const frac = (x) => Math.max(0, Math.min(1, x));
  return {
    begin(id, detail = '', at = now()) { touch(get(id), detail, at); }, // at: when it began (the page's code: 0)
    bytes(id, loaded, total, detail = '') {
      const s = get(id);
      if (touch(s, `${mb(loaded)}${total ? ` / ${mb(total)}` : ''} MB${detail ? ` · ${detail}` : ''}`)) {
        s.frac = Math.max(s.frac, total ? frac(loaded / total) : 0);
      }
    },
    steps(id, done, of, name) {
      const s = get(id);
      if (touch(s, `${name} (${done + 1}/${of})`)) s.frac = Math.max(s.frac, of ? frac(done / of) : 0);
    },
    note(id, detail) { touch(get(id), detail); },
    wait(id, detail) { const s = get(id); if (live(s)) { if (s.state === 'pending') touch(s); s.detail = detail; } },
    end(id, detail) {
      const s = get(id);
      if (!live(s)) return;
      touch(s, detail);
      Object.assign(s, { state: 'done', frac: 1, t1: now() });
    },
    // the stage that failed, or (id null) the first active one: the startup stops there
    fail(id, message) {
      const s = id ? get(id) : all.find((x) => x.state === 'active') ?? all.find(live) ?? all.at(-1);
      Object.assign(s, { state: 'failed', detail: message, t1: now() });
      error ??= { id: s.id, label: s.label, message };
    },
    view() {
      const w = all.reduce((a, s) => a + s.weight, 0);
      shown = Math.max(shown, all.reduce((a, s) => a + s.weight * s.frac, 0) / w);
      const active = all.filter((s) => s.state === 'active');
      const idle = now() - moved;
      return { total: shown, error, done: all.every((s) => s.state === 'done'),
        current: active[0] ?? null, stalled: !error && active.length && idle > stallMs ? idle : 0,
        stages: all.map((s) => ({ ...s, ms: s.t0 === null ? null : (s.t1 ?? now()) - s.t0 })) };
    },
  };
}

export const mb = (bytes) => (bytes / 1e6).toFixed(bytes < 1e7 ? 2 : 1);
