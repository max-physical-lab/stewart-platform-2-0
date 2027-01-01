// The six axes against time, one strip each: a routine's envelope as the host sent it (host/routines/model.py plot: the lowest and highest row of each
// column), so a sweep that turns many times in a column shows as its swing; or, with `line`, one value a sample (a recorded run's pose: rundata.js).
// A strip is scaled to its own peak (the label says it), the zero line
// is drawn, the axis colors are the page's (--pose-*, as the Playground's sliders). Pure drawing: no state but the last plot (a resize redraws it).
import { setVar } from 'hwc/control/style.js';
import { el, num } from 'hwc/control/ui.js';
import { AXIS_NAMES as AXES, AXIS_UNITS as UNITS } from '../poseaxes.js';

const STRIP = 44, GUTTER = 64, FOOT = 18, PAD = 4;

/** @returns {{root: HTMLElement, draw: (plot: any | null) => void}} */
export function makePlot(what = 'the routine', none = 'no routine compiled') {
  const canvas = el('canvas', { class: 'rplot', role: 'img', 'aria-label': `${what}: each axis against time` });
  let last = null;
  const css = (name) => getComputedStyle(canvas).getPropertyValue(name).trim();

  function paint() {
    const w = canvas.clientWidth, h = STRIP * AXES.length + FOOT;
    const dpr = globalThis.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    setVar(canvas, '--rplot-h', `${h}px`);
    const g = canvas.getContext('2d');
    if (!g || w === 0)
      return;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    g.font = `${css('--text-chart')} ${css('--font-mono')}`;
    const ink = css('--ink-muted'), line = css('--field-line');
    if (!last) {
      g.fillStyle = ink;
      g.fillText(none, GUTTER, STRIP / 2);
      return;
    }
    const { t, end, lo, hi, line: asLine = false } = last, x0 = GUTTER, x1 = w - PAD, X = (s) => x0 + (x1 - x0) * (s / end);
    for (let a = 0; a < AXES.length; a++) {
      const top = a * STRIP + PAD, mid = top + (STRIP - 2 * PAD) / 2, half = (STRIP - 2 * PAD) / 2;
      const peak = Math.max(1e-9, ...lo.map((r) => Math.abs(r[a])), ...hi.map((r) => Math.abs(r[a])));
      g.strokeStyle = line;
      g.lineWidth = 1;
      g.beginPath();
      g.moveTo(x0, mid);
      g.lineTo(x1, mid);
      g.stroke();
      g.fillStyle = g.strokeStyle = css(`--pose-${AXES[a]}`);
      g.beginPath();
      t.forEach((s, i) => {
        const y = mid - (hi[i][a] / peak) * half;
        if (i)
        g.lineTo(X(s), y); else
        g.moveTo(X(s), y);
      });
      if (asLine) {
        g.lineWidth = 1.5;
        g.stroke();
      } else {
        for (let i = t.length - 1; i >= 0; i--)
          g.lineTo(X(t[i]), mid - (lo[i][a] / peak) * half);
        g.closePath();
        g.globalAlpha = 0.85;
        g.fill();
        g.globalAlpha = 1;
      }
      g.fillStyle = css('--ink');
      g.fillText(AXES[a], PAD, mid + 3);
      g.fillStyle = ink;
      g.fillText(`±${num(peak, 2)} ${UNITS[a]}`, PAD + 28, mid + 3);
    }
    g.fillStyle = ink;
    for (const f of [0, 0.5, 1]) {
      const s = f * end;
      g.textAlign = f === 1 ? 'right' : f === 0 ? 'left' : 'center';
      g.fillText(`${num(s, 1)} s`, f === 0 ? x0 : X(s), STRIP * AXES.length + 12);
    }
    g.textAlign = 'left';
  }
  if (typeof ResizeObserver !== 'undefined')
    new ResizeObserver(paint).observe(canvas);
  return { root: canvas, draw(plot) {
    last = plot;
    paint();
  } };
}
