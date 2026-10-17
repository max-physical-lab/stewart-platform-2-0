// The motor-to-platform simulation off the main thread (control page: a run
// takes seconds and would freeze the page). Message in: {scenario (name in
// scenarios.js), opts (rate, speed, acc), rig, mech (params.js mechModel),
// servo (servo.json params)}; out: {res} (simulate() result + computeMs) or
// {error}. Imports only dependency-free modules (no import map in workers).
import { makePlatform } from '../kin/platform.js';
import { SCENARIOS } from './scenarios.js';
import { simulate } from './sim.js';

self.onmessage = ({ data: { scenario, opts, rig, mech, servo } }) => {
  try {
    const sc = SCENARIOS[scenario];
    if (!sc) throw new Error(`unknown scenario ${scenario}: ${Object.keys(SCENARIOS)}`);
    const t0 = performance.now();
    const res = simulate({ P: makePlatform(rig), mech, servo, ...sc, ...opts });
    res.computeMs = performance.now() - t0;
    self.postMessage({ res });
  } catch (e) {
    self.postMessage({ error: e.message });
  }
};
