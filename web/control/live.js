// Main-thread side of the live engine (sim/live.js worker): starts it, sends
// the user's commands, and puts the simulated platform on the model at every
// frame. Telemetry frames go to onFrame (panels), plans to onPlan, errors to
// onError. The engine runs only while a live mode (Stream / Move) is on.
const RATE = 800; // host F5 rate (Hz): docs/mechanics.md §4
const MODEL_PERIOD = 4e-3; // s: within 2e-4 mm of the 1 ms model (tests/sim.test.mjs)

export function makeLive(app, { onFrame = () => {}, onPlan = () => {}, onError = () => {} } = {}) {
  let worker = null, scale = 1, shown = null; // shown: the pose last put on the model

  function start() {
    if (worker) return;
    if (!app.sim) { onError('the live engine needs assets/servo.json and the gearbox build (npm run assets)'); return; }
    const w = new Worker(new URL('../sim/live.js', import.meta.url), { type: 'module' });
    worker = w;
    shown = null;
    w.onmessage = ({ data }) => {
      if (w !== worker) return;
      if (data.type === 'frame') {
        // at rest the frames repeat the pose: no IK, no shadow pass, no render
        if (!shown || data.pose.some((x, k) => Math.abs(x - shown[k]) > 1e-6)) {
          app.kin.setPose(data.pose);
          shown = data.pose;
        }
        onFrame(data);
      } else if (data.type === 'planned') onPlan(data);
      else if (data.type === 'error') {
        if (data.fatal) stop(); // the next start() is a fresh engine
        onError(data.message, !!data.fatal);
      }
    };
    // an error the worker did not catch ends its loop: stopped, like a fatal one
    w.onerror = (e) => {
      if (w !== worker) return;
      stop();
      onError(`live engine failed: ${e.message}`, true);
    };
    w.postMessage({ type: 'init', rig: app.rig, mech: app.sim.model(), servo: app.servo,
      rate: RATE, modelPeriod: MODEL_PERIOD });
    w.postMessage({ type: 'timescale', k: scale });
  }

  function stop() {
    worker?.terminate();
    worker = null;
  }

  const send = (msg) => worker?.postMessage(msg);
  return {
    start, stop, running: () => !!worker,
    stream: (pose) => send({ type: 'stream', pose }),
    move: (target, speed) => send({ type: 'move', target, speed }),
    reset: () => send({ type: 'reset' }),
    timescale: (k) => { scale = k; send({ type: 'timescale', k }); },
    rate: RATE,
  };
}
