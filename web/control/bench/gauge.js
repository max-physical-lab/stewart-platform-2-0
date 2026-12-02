// The Z gauge: a vertical bar, the motion space's z extent shaded, the target (dashed) and the platform now (solid) on it. Pure DOM.
import { setVar } from '../style.js';
import { num, round } from '../ui.js';

export function makeGauge({ band, tgt, now, hi, lo, box }) {
  band.classList.add('gauge-band'); tgt.classList.add('gauge-tgt'); now.classList.add('gauge-now');
  let a = -1, b = 1;
  const span = () => b - a;
  // the height of z on the bar, in percent from the top, to 0.01 (the CSS top); the text keeps two decimals
  const at = (z) => round(100 * (1 - (Math.min(b, Math.max(a, z)) - a) / span()), 2);
  const y = (z) => `${num(at(z), 2)}%`;
  return {
    range(lo_, hi_) {
      const pad = 0.12 * (hi_ - lo_ || 1);
      a = lo_ - pad; b = hi_ + pad;
      setVar(band, '--band-top', y(hi_)); setVar(band, '--band-bottom', `${num(100 - at(lo_), 2)}%`);
      hi.textContent = num(hi_, 0); lo.textContent = num(lo_, 0);
      box.title = `the motion space's z: ${num(lo_, 1)} … ${num(hi_, 1)} mm`;
    },
    target: (z) => { setVar(tgt, '--tgt-top', y(z)); },
    now: (z) => { setVar(now, '--now-top', y(z)); },
  };
}
