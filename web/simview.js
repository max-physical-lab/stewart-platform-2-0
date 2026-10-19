// Simulated runs on the agent page, played back on the twin: the host runs a
// script on the simulated machine (host/simulate.py: the host streaming it to
// the drives, the MuJoCo plant) and sends it sampled; this module only asks
// and plays (no simulation in the browser). Every frame shows the plate's
// true pose and the machine's joints there (legs, cranks and the gearbox
// pulleys drawn from them, the host's: no IK in the page). Read-only by
// design: driven by window.twin.simulate(name) or ?sim=<name>.
import { ask } from './inspect.js';

const fmt = (a, d = 2) => a.map((x) => x.toFixed(d).padStart(7)).join('');
const RPM = 60 / (2 * Math.PI);

export function attachSim(viewer, kin, status) {
  let raf = 0, pending = null, gen = 0; // bumped by stop() (and so by play, frame): a run asked before it is not played

  // Ask the host for a run of script `name` (its first run of a script takes
  // seconds; the same script again is kept) and play it at `playback` × real
  // time. Resolves with the run after the first pass (a loop keeps playing)
  // or when stopped.
  async function run(name, { playback = 0.25, loop = false } = {}) {
    stop();
    const my = gen;
    if (status) status.textContent = `sim ${name}: running on the host…`;
    let res;
    try {
      res = await ask('simulate', { scenario: name });
    } catch (e) {
      if (status && my === gen) status.textContent = `sim ${name}: ${e.message}`;
      throw e;
    }
    if (my === gen) await play(res, { playback, loop });
    return res;
  }

  function stop() {
    gen++;
    cancelAnimationFrame(raf);
    pending?.();
    pending = null;
  }

  // onFrame(frame, res) after each shown frame.
  function play(res, { playback = 0.25, loop = false, onFrame = null } = {}) {
    stop();
    const F = res.frames, T = F[F.length - 1].t - F[0].t;
    if (!(T > 0)) { show(F[0], res); onFrame?.(F[0], res); viewer.flush(); return Promise.resolve(); } // one frame
    const at = (t) => F[Math.min(F.length - 1, Math.round(t * res.fps))];
    return new Promise((done) => {
      pending = done;
      const start = performance.now();
      const frame = () => {
        let t = ((performance.now() - start) / 1000) * playback;
        if (t > T) {
          if (pending === done) { pending = null; done(); }
          if (!loop) { show(F[F.length - 1], res); onFrame?.(F[F.length - 1], res); viewer.flush(); return; }
          t %= T;
        }
        const f = at(t);
        show(f, res);
        onFrame?.(f, res);
        viewer.flush(); // in this frame (a coalesced render would wait for the next)
        raf = requestAnimationFrame(frame);
      };
      frame();
    });
  }

  function show(f, res) {
    kin.place(f.pose, f.joints); // the machine's own joints there: no IK in the page
    if (!status) return;
    const err = f.pose.map((x, k) => x - f.setpoint[k]);
    status.textContent = `sim ${res.name}  t ${f.t.toFixed(3)} s   (run on the host in ${res.ms} ms)\n`
      + `pose  ${fmt(f.pose)}\nerror ${fmt(err, 3)}   (to the host's setpoint)\n`
      + `drive load ${(100 * Math.max(...f.load)).toFixed(0)} %   motor ${f.qd ? fmt(f.qd.map((w) => w * res.ratio * RPM), 0) : '   —'} RPM`;
  }

  // Show a run's frame nearest time t (s), without playback.
  function frame(res, t) {
    stop();
    const f = res.frames.reduce((a, b) => (Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a));
    show(f, res);
    viewer.flush();
    return f;
  }

  return { run, play, frame, stop };
}
