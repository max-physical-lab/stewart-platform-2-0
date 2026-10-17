// Script card (Script mode) of the user's control page: run a scenario
// (web/sim/scenarios.js) through the motor-to-platform simulation in a worker
// (sim/worker.js; the page stays live and Stop cancels), then play it back on
// the model; the readout (pose, error, motor torque, RPM) is written by
// the panels (onFrame). Stopping hands the model back to the pose sliders.
import { SCENARIOS } from '../sim/scenarios.js';
import { button, buttons, card, checkbox, el, note, select } from './ui.js';

// Host update rates (Hz): 800 is the recommended F5 stream (docs/mechanics.md §4).
const RATES = [400, 800, 1000];
const SPEEDS = [0.1, 0.25, 0.5, 1];

// onFrame(logEntry, run, name) for every played frame (the target ghost, panels).
export function simPanel(app, { onStart, onStop, onFrame = () => {} }) {
  if (!app.sim) {
    return { root: card('Simulation',
      el('p', { class: 'note warn' }, 'needs assets/servo.json and the gearbox build (npm run assets)')),
    stop: () => {} };
  }
  let playing = false, worker = null, ticker = 0, runs = 0;
  const names = app.sim.scenarios;
  const scenario = select('scenario', names.map((n) => [n, n]), 'sway', (n) => describe.set(SCENARIOS[n].label));
  const describe = note();
  describe.set(SCENARIOS.sway.label);
  const rate = select('host rate', RATES.map((r) => [r, `${r} Hz`]), '800', () => {});
  const speed = select('playback', SPEEDS.map((s) => [s, `${s}×`]), '0.25', () => {});
  const loop = checkbox('loop', true);
  const status = note();

  // A run in progress (computing or playing) ends; the sliders take over again.
  function stop() {
    if (!playing) return;
    playing = false;
    worker?.terminate(); // an unfinished computation is dropped
    worker = null;
    clearInterval(ticker);
    app.sim.stop();
    status.set('');
    onStop();
  }

  // Compute in a worker (seconds), then play the result back on the model.
  function run() {
    stop();
    onStart();
    playing = true;
    const id = ++runs; // late callbacks of an older run are ignored
    const t0 = performance.now(), name = scenario.get(), looping = loop.get();
    const elapsed = () => `${((performance.now() - t0) / 1000).toFixed(0)} s`;
    status.set('computing… 0 s');
    ticker = setInterval(() => status.set(`computing… ${elapsed()}`), 1000);
    const w = new Worker(new URL('../sim/worker.js', import.meta.url), { type: 'module' });
    worker = w;
    const fail = (msg) => { if (w !== worker) return; stop(); status.set(msg, 'bad'); };
    w.onerror = (e) => fail(`worker failed: ${e.message}`);
    w.onmessageerror = () => fail('worker result could not be read');
    w.onmessage = ({ data }) => {
      if (w !== worker) return;
      clearInterval(ticker);
      w.terminate();
      worker = null;
      if (data.error) { stop(); status.set(data.error, 'bad'); return; }
      status.set(`playing${looping ? ' (loop)' : ''} · computed in ${elapsed()}`);
      app.sim.play(data.res, { playback: +speed.get(), loop: looping, label: name,
        onFrame: (r, res) => onFrame(r, res, name) })
        .then(() => { if (!looping && playing && id === runs) status.set('done — Stop returns to the sliders'); });
    };
    w.postMessage({ scenario: name, opts: { rate: +rate.get() },
      rig: app.rig, mech: app.sim.model(), servo: app.servo });
  }

  const runBtn = button('Run', run, true);
  const root = card('Script (motor → platform)',
    scenario.root, describe.root, rate.root, speed.root, loop.root,
    buttons(runBtn, button('Stop', stop)), status.root);
  return { root, stop, playing: () => playing };
}
