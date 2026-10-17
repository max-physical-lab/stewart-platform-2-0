// Run the motor-to-platform simulation in the page and play it back on the
// twin: every frame shows the simulated pose (FK of the simulated cranks), so
// legs, cranks and the gearbox pulleys (16× / 4× the crank) move as computed.
// Read-only by design: driven by window.twin.simulate(name) or ?sim=<name>.
// Runs start at rest at `home` (motion_space.json's) and play the scenario
// as offsets from it.
import { makePlatform } from '../kin/platform.js';
import { mechModel } from './params.js';
import { SCENARIOS } from './scenarios.js';
import { simulate } from './sim.js';

const fmt = (a, d = 2) => a.map((x) => x.toFixed(d).padStart(7)).join('');

export function attachSim(viewer, byId, catalog, rig, kin, servo, home, status) {
  const scene = { catalog, geometries: new Map([...byId].map(([id, m]) => [id, m.geometry])) };
  let mech = null, raf = 0, pending = null;
  // mass model of the twin (plain data: also what a worker needs to simulate)
  const model = () => (mech ??= mechModel(scene, rig));

  // Simulate a scenario (name or {trajectory, duration}) and play it at
  // `playback` × real time; other options (rate, speed = F5 RPM, acc) go to
  // simulate(). Resolves with the run after the first pass (a loop keeps
  // playing) or when stopped.
  function run(scenario, { playback = 0.25, loop = false, ...opts } = {}) {
    const sc = typeof scenario === 'string' ? SCENARIOS[scenario] : scenario;
    if (!sc) throw new Error(`unknown scenario ${scenario}: ${Object.keys(SCENARIOS)}`);
    const t0 = performance.now();
    const res = simulate({ P: makePlatform(rig), mech: model(), servo, home, ...sc, ...opts });
    res.computeMs = performance.now() - t0;
    return play(res, { playback, loop, label: typeof scenario === 'string' ? scenario : 'custom' })
      .then(() => res);
  }

  function stop() {
    cancelAnimationFrame(raf);
    pending?.();
    pending = null;
  }

  // onFrame(logEntry, res) after each shown frame (e.g. a target ghost, panels);
  // its torqueRange and load span every log entry since the previous frame
  // (a 1 ms entry alone misses the peaks between frames).
  function play(res, { playback = 0.25, loop = false, label = '', onFrame = null } = {}) {
    stop();
    const log = res.log, T = log[log.length - 1].t - log[0].t;
    let prev = -1;
    const merge = (range, load, from, to) => { // entries [from, to) into range, load
      for (let j = from; j < to; j++) {
        log[j].torqueRange.forEach(([lo, hi], i) => { range[i] = [Math.min(range[i][0], lo), Math.max(range[i][1], hi)]; });
        log[j].load.forEach((l, i) => { load[i] = Math.max(load[i], l); });
      }
    };
    const shown = (k) => {
      const range = log[k].torqueRange.map((r) => [...r]), load = [...log[k].load];
      if (k > prev) merge(range, load, prev + 1, k);
      else if (k < prev) { merge(range, load, prev + 1, log.length); merge(range, load, 0, k); } // a loop starting over
      // k === prev: the same entry again, nothing in between
      prev = k;
      onFrame?.({ ...log[k], torqueRange: range, load }, res);
    };
    return new Promise((done) => {
      pending = done;
      const start = performance.now();
      const frame = () => {
        let t = ((performance.now() - start) / 1000) * playback;
        if (t > T) {
          if (pending === done) { pending = null; done(); }
          if (!loop) { show(log[log.length - 1], res, label); shown(log.length - 1); viewer.flush(); return; }
          t %= T;
        }
        const k = Math.min(log.length - 1, Math.round(t / (log[1].t - log[0].t)));
        show(log[k], res, label);
        shown(k);
        viewer.flush(); // in this frame, with the panels (a coalesced render would wait for the next)
        raf = requestAnimationFrame(frame);
      };
      frame();
    });
  }

  function show(r, res, label) {
    kin.setPose(r.pose);
    if (!status) return; // a page with its own panels
    const err = r.pose.map((x, k) => x - r.target[k]);
    const tau = Math.max(...r.motorTorque.map(Math.abs));
    status.textContent = `sim ${label}  t ${r.t.toFixed(3)} s   (computed in ${res.computeMs?.toFixed(0) ?? '?'} ms)\n`
      + `pose  ${fmt(r.pose)}\nerror ${fmt(err, 3)}\n`
      + `motor torque max ${(tau * 1e3).toFixed(1)} mN·m, drive load ${(100 * Math.max(...r.load)).toFixed(0)} %   `
      + `motor ${fmt(r.qd.map((w) => (w * res.ratio * 60) / (2 * Math.PI)), 0)} RPM`;
  }

  // Show the logged state nearest time t (s) of a run, without playback.
  function frame(res, t, label = '') {
    stop();
    const r = res.log.reduce((a, b) => (Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a));
    show(r, res, label);
    return r;
  }

  return { run, play, frame, stop, model, scenarios: Object.keys(SCENARIOS) };
}
