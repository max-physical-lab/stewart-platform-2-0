// Size: 56 lines, under the 150 target: the TIME row of the console (a sim's). Its state (logMax, kMax, top, held, the slider)
// is read only here: configure(simInfo) and frame(k, rtMax) are the console's only ways in, so it moves as one unit.
// TIME (a sim's): Pause (pause.js), the time scale (timescale.js: log, to hello.sim.kMax, hatched past what this computer runs).
// The range is the kit's slider (readout none: rateOut shows the text, the hatch and the capped class are this file's); the value takes
// settle() on each drag (the kit's limit: the user's values only), so the box and the host see the settled value.
import { setVar } from '../style.js';
import { bindLock } from '../gate/bind.js';
import { LO, ceiling, cut, rateText, settle } from '../timescale.js';
import { slider } from 'hwc/ui/index.js';
import { el, num, put, tag } from '../ui.js';
import { inflight } from '../proto/inflight.js';

// onRate(k): the asked rate (the send begins the wait: inflight.js); pause: Pause's node (pause.js); gate: the lease gate.
// Returns the row node, and configure(simInfo) (hello.sim: {kMax} | null, a real machine: no row) and frame(k, rtMax) (every frame:
// the session's timescale, its measured ceiling or null).
export function makeRate({ pause, onRate, gate }) {
  // the track's top, log2 of hello.sim.kMax (configure): declared before the slider whose limit reads it
  let logMax = 2, kMax = null, top = 2, held = false; // top: the ceiling, log2; held: a hand on it (the asked rate: web/control/proto/inflight.js)
  const sl = slider({ label: { text: 'time scale (log2)', hidden: true }, min: LO, max: 2, step: 0.01, value: 0, readout: 'none',
    valuetext: (x) => rateText(2 ** x), attrs: { id: 'rate' }, limit: (x) => settle(x, logMax),
    onInput: (x) => show_(2 ** x), onChange: (x) => ask(x) });
  const rate = tag(sl.range, 'sim.timescale', 'bar.rate');
  bindLock(rate, gate, 'sim.timescale'); // the TIME slider waits for the lease only (taken while paused)
  const rateOut = el('output', { id: 'rate-out' }, '–'), rateMax = el('span', { class: 'muted' }, '');
  const show_ = (k) => {
    put(rateOut, rateText(k));
    rateOut.classList.toggle('capped', Math.log2(k) >= top - 1e-6);
  };
  const ask = (v) => onRate(2 ** v);
  rate.addEventListener('pointerdown', () => {
    held = true;
  });
  window.addEventListener('pointerup', () => {
    held = false;
  });
  rate.addEventListener('dblclick', () => {
    const v = Math.min(0, logMax);
    sl.set(v);
    show_(2 ** v);
    ask(v);
  });
  const time = el('div', { class: 'row time' }, el('b', {}, 'TIME'), pause, rate, rateOut, rateMax);
  time.title = 'simulated time ÷ real time (log). Hatched: past what this computer runs (max); asked there, it runs as fast as it can. Double-click: 1× (or, when this computer cannot run 1×, its fastest)';

  return {
    row: time,
    // hello.sim: {kMax} | null (a real machine: no time)
    configure(simInfo) {
      kMax = simInfo?.kMax ?? null;
      time.hidden = !simInfo;
      if (!kMax)
        return;
      logMax = Math.log2(kMax);
      sl.span(LO, logMax);
      inflight.drop('sim.timescale');
    },
    // every frame of a simulation: k the session's timescale, rtMax its ceiling (null: not measured yet)
    frame(k, rtMax) {
      if (!kMax)
        return;
      top = ceiling(kMax, rtMax);
      setVar(rate, '--cut', `${num(cut(top, logMax), 1)}%`);
      put(rateMax, rtMax == null ? '' : `max ${rateText(Math.min(kMax, rtMax))}`);
      if (held)
        return;
      const want = Math.min(logMax, Math.log2(inflight.askedValues('sim.timescale')?.k ?? k));
      if (Math.abs(sl.get() - want) > 1e-6)
        sl.set(want);
      show_(2 ** want);
    },
  };
}
