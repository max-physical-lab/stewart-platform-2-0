// The Z gauge: a vertical bar, the motion space's z extent shaded, the target (dashed) and the platform now (solid) on it. Pure DOM.
export function makeGauge({ band, tgt, now, hi, lo, box }) {
  let a = -1, b = 1;
  const span = () => b - a;
  const y = (z) => `${(100 * (1 - (Math.min(b, Math.max(a, z)) - a) / span())).toFixed(2)}%`;
  return {
    range(lo_, hi_) {
      const pad = 0.12 * (hi_ - lo_ || 1);
      a = lo_ - pad; b = hi_ + pad;
      band.style.top = y(hi_); band.style.bottom = `${100 - parseFloat(y(lo_))}%`;
      hi.textContent = `${hi_.toFixed(0)}`; lo.textContent = `${lo_.toFixed(0)}`;
      box.title = `the motion space's z: ${lo_.toFixed(1)} … ${hi_.toFixed(1)} mm`;
    },
    target: (z) => { tgt.style.top = y(z); },
    now: (z) => { now.style.top = y(z); },
  };
}
