// The live engine (control page, Stream and Move modes): the simulator
// (sim.js makeSim, 4 ms mechanism model, servo every DT, host F5 at `rate`)
// runs against the wall clock in a worker, and the host's setpoint comes
// from the user:
//   stream: slider poses -> setpoint.js filter -> 800 Hz setpoint
//   move:   planned minimum-jerk move (plan.js) from the current setpoint at
//           rest (refused while it still moves), then the stream filter holds
//           its end; a stream command cuts a move short where it is, at its speed
// A setpoint the legs cannot reach is not sent: the host keeps the last
// reachable one (flagged in the frame). If the machine cannot keep up, the
// simulated clock slows down (rt < 1) instead of skipping steps. A failing
// simulation restarts at home (error message, then frames from t = 0); one
// that fails again within RETRY s of simulated time stops for good (error
// with fatal: true; a new worker starts over).
//
// In:  {type:'init', rig, mech, servo, rate, modelPeriod} · {type:'stream', pose}
//      {type:'move', target, speed} · {type:'timescale', k} · {type:'reset'}
// Out: {type:'frame', …} ~60 Hz · {type:'planned', T, Tmin, binding} · {type:'error', message}
import { makePlatform } from '../kin/platform.js';
import { makeDynamics } from './dynamics.js';
import { RPM_MAX, planMove, streamBudget } from './plan.js';
import { makeStreamFilter } from './setpoint.js';
import { makeSim } from './sim.js';

const FRAME = 1 / 60; // s of wall time between frames
const MAX_CHUNK = 0.05; // s of simulated time per tick at most (stays responsive)
const HOME = [0, 0, 0, 0, 0, 0];
const RETRY = 1; // s of simulated time a restart must survive

let cfg = null, sim = null, filter = null, check = null, planner = null, move = null, timer = 0;
let simClock = 0, wallLast = 0, k = 1, last = { ok: true, pose: HOME }, unreachable = false;
let lastFrame = 0, rtSim = 0, rtWall = 0, restarted = false;

function start() {
  const { rig, mech, servo, rate, modelPeriod } = cfg;
  const P = makePlatform(rig), dyn = makeDynamics(P, mech);
  planner = { P, dyn, mech, servo, rate }; // planMove resets P itself
  // the filter's budget follows the setpoint on a platform of its own
  const Pf = makePlatform(rig);
  filter = makeStreamFilter(streamBudget({ P: Pf, dyn: makeDynamics(Pf, mech), mech, servo, rate }));
  check = makePlatform(rig); // reachability of setpoints, its own branch state
  move = null;
  last = { pose: [...HOME] };
  // F5 speed capped at the smooth limit: also bounds the step back from a held setpoint
  sim = makeSim({ P: makePlatform(rig), mech, servo, rate, modelPeriod, speed: RPM_MAX, setpoint });
  simClock = 0;
  wallLast = performance.now();
  rtSim = rtWall = 0;
}

// The host's setpoint at its tick t.
function setpoint(t) {
  let pose;
  if (move && t < move.t0 + move.plan.T) pose = move.plan.trajectory(t - move.t0);
  else {
    if (move) { filter.reset(move.target); move = null; } // hand over, at rest
    pose = filter.at(t);
  }
  unreachable = !check.solve(pose).ok;
  if (!unreachable) last = { pose };
  return last.pose;
}

function tick() {
  const now = performance.now(), wall = (now - wallLast) / 1000;
  wallLast = now;
  const due = Math.min(simClock + wall * k, simClock + MAX_CHUNK);
  try {
    sim.advance(due);
  } catch (e) {
    if (restarted && simClock < RETRY) { // the same failure again: do not loop
      postMessage({ type: 'error', message: `simulation stopped (failed twice): ${e.message}`, fatal: true });
      return;
    }
    postMessage({ type: 'error', message: `simulation failed, restarted at home: ${e.message}` });
    start(); // its clock starts over: nothing of the old run is replayed
    restarted = true;
    timer = setTimeout(tick, 4);
    return;
  }
  if (simClock >= RETRY) restarted = false;
  rtSim += due - simClock;
  rtWall += wall;
  simClock = due;
  if (now - lastFrame >= FRAME * 1000) {
    lastFrame = now;
    frame();
  }
  timer = setTimeout(tick, 4);
}

function frame() {
  const st = sim.state(), env = sim.takeEnvelope();
  postMessage({ type: 'frame', t: st.t, pose: st.pose, setpoint: st.target, q: st.q, qTarget: st.qTarget,
    qd: st.qd, motorTorque: st.motorTorque, torqueRange: env.range, load: env.load, ratio: sim.ratio,
    rt: rtWall > 0 ? rtSim / rtWall : 1, behind: rtWall > 0 && rtSim / rtWall < 0.95 * k, unreachable,
    move: move ? { progress: Math.min(1, (st.t - move.t0) / move.plan.T), T: move.plan.T } : null });
  rtSim = rtWall = 0;
}

self.onmessage = ({ data }) => {
  try {
    if (data.type === 'init') {
      cfg = data;
      start();
      clearTimeout(timer);
      tick();
    } else if (data.type === 'stream') {
      if (move) { // take over mid-move at the move's own velocity
        const t = sim.steps() * sim.dt - move.t0, h = 1e-3, f = move.plan.trajectory;
        const vel = f(t + h).map((x, i) => (x - f(t - h)[i]) / (2 * h));
        filter.reset(last.pose, vel);
        move = null;
      }
      filter.set(data.pose);
    } else if (data.type === 'move') {
      // a minimum-jerk move starts at rest: from where the host's setpoint is now
      if (move || filter.moving()) throw new Error('still moving: Go again once it has settled');
      const from = last.pose, t0 = sim.steps() * sim.dt;
      const plan = planMove(planner, from, data.target, data.speed);
      move = { plan, t0, target: [...data.target] };
      postMessage({ type: 'planned', T: plan.T, Tmin: plan.Tmin, binding: plan.binding });
    } else if (data.type === 'timescale') {
      k = data.k;
    } else if (data.type === 'reset') {
      start();
    }
  } catch (e) {
    postMessage({ type: 'error', message: e.message });
  }
};
