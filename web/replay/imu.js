// The run's plate IMU (meta.streams.imu, written by host/served/tape_export.py from the tape's aux lines, host/tapes/imutape.py): the
// specific force (g) and the body rate (°/s), x y z, as two strips on the run's own time axis (the ball plot's: 0 to the run's end) with the
// playhead; a click or drag seeks, as the ball plot does. A time bin (BINS across the run) draws its min–max as a faint bar and its mean as
// the line, so a 200 Hz record is one column per bin, not a path of 24,000 points redrawn every frame. Not drawn: an orientation (a moving
// plate's tilt is not the gravity's) and the die's temperature (#481: the formula is not trusted). A run with no series hides the strips.
import { nice } from '../control/chart/timeaxis.js';
import { DEG_PER_RAD } from '../shared/units.js';

export const BINS = 1200; // time bins across the run: more than the pixels of any canvas here
const AXES = ['--pose-x', '--pose-y', '--pose-z']; // x, y, z: the pose's three hues (hwc/web/look/tokens.css)
const L = 30, R = 6, T = 14, B = 16, GAP = 16; // px: as plot.js (left gutter, right edge, the label row, the time labels) and the strips' gap

// the largest magnitude of rows (n×3), at least `floor`: no spread operator (a run of 26,000 rows is 78,000 arguments)
function peak(rows, floor) {
  let m = floor;
  for (const r of rows)
    for (const x of r)
    if (Math.abs(x) > m)
    m = Math.abs(x);
  return m;
}

// one axis's bins over the run: the lowest, highest and mean value of the samples in each bin (NaN where none), and the count
function bins(ts, rows, T1, a) {
  const lo = new Float64Array(BINS).fill(NaN), hi = new Float64Array(BINS).fill(NaN), mean = new Float64Array(BINS).fill(NaN);
  const sum = new Float64Array(BINS), n = new Uint32Array(BINS);
  ts.forEach((t, i) => {
    const v = rows[i]?.[a];
    if (!Number.isFinite(v))
      return;
    const b = Math.min(BINS - 1, Math.max(0, Math.floor((t / T1) * BINS)));
    lo[b] = n[b] ? Math.min(lo[b], v) : v;
    hi[b] = n[b] ? Math.max(hi[b], v) : v;
    sum[b] += v;
    n[b] += 1;
  });
  for (let b = 0; b < BINS; b++)
    if (n[b])
    mean[b] = sum[b] / n[b];
  return { lo, hi, mean, n };
}

// The strips as the plot draws them, pure (no DOM; the tests read it): {T1, strips: [{key, name, unit, top, axes: [bins] ×3}]}, or null when
// the run has no series. Each strip's scale is symmetric about 0, its top the nice value of its largest sample (at least 1 g, 10 °/s).
export function imuModel(run) {
  const s = run?.meta?.streams?.imu;
  const t = run?.t;
  if (!s?.t?.length || !t?.length)
    return null;
  const T1 = t[t.length - 1];
  if (!(T1 > 0))
    return null;
  const gyro = s.w.map((r) => r.map((x) => x * DEG_PER_RAD));
  const specs = [{ key: 'accel', name: 'specific force', unit: 'g', rows: s.f, floor: 1 }, { key: 'gyro', name: 'body rate', unit: '°/s', rows: gyro, floor: 10 }];
  return {
    T1,
    strips: specs.map(({ key, name, unit, rows, floor }) => ({
      key, name, unit, top: nice(peak(rows, floor)), axes: [0, 1, 2].map((a) => bins(s.t, rows, T1, a)),
    })),
  };
}

// y (px) of a value on a strip: +top at the frame's top edge, −top at its bottom edge (the scale is symmetric about 0)
const yOf = (st, y0, hh) => (v) => y0 + hh - ((v + st.top) / (2 * st.top)) * hh;

// one strip's frame: its name and units above it, the axes' letters, the ticks (+top, 0, −top), the zero line and the frame
function paintFrame(g, tok, st, w, y0, hh) {
  const y = yOf(st, y0, hh);
  g.fillStyle = tok('--panel-muted');
  g.textAlign = 'left';
  g.fillText(`${st.name}, ${st.unit}`, L, y0 - 3);
  AXES.forEach((token, a) => {
    g.fillStyle = tok(token);
    g.fillText('xyz'[a], w - R - 36 + a * 12, y0 - 3);
  });
  g.fillStyle = tok('--panel-muted');
  g.textAlign = 'right';
  g.textBaseline = 'middle';
  g.fillText(`+${st.top}`, L - 6, y(st.top));
  g.fillText('0', L - 6, y(0));
  g.fillText(`−${st.top}`, L - 6, y(-st.top));
  g.strokeStyle = tok('--panel-grid');
  g.beginPath();
  g.moveTo(L, y(0));
  g.lineTo(w - R, y(0));
  g.stroke();
  g.strokeStyle = tok('--panel-line');
  g.strokeRect(L, y0, w - L - R, hh);
}

// one axis of a strip: each bin's min–max as a faint bar, the bins' means as the line (a gap where a bin holds no sample)
function paintBins(g, color, bn, xb, y) {
  g.strokeStyle = color;
  g.lineWidth = 1;
  g.globalAlpha = 0.3;
  g.beginPath();
  for (let b = 0; b < BINS; b++)
    if (bn.n[b]) {
    g.moveTo(xb(b), y(bn.lo[b]));
    g.lineTo(xb(b), y(bn.hi[b]));
  }
  g.stroke();
  g.globalAlpha = 1;
  g.lineWidth = 1.3;
  g.beginPath();
  let pen = false;
  for (let b = 0; b < BINS; b++) {
    if (!bn.n[b]) {
      pen = false;
      continue;
    }
    if (pen)
      g.lineTo(xb(b), y(bn.mean[b])); else
      g.moveTo(xb(b), y(bn.mean[b]));
    pen = true;
  }
  g.stroke();
}

// The strips on a canvas of their own (hidden until a run with a series is loaded), the ball plot's time axis and playhead: `onSeek(t)`.
// -> {root, load(run), at(s), dispose()}
export function imuPlot({ height = 180, onSeek = (..._a) => {} } = {}) {
  const canvas = document.createElement('canvas');
  canvas.style.height = `${height}px`;
  canvas.style.cursor = 'ew-resize';
  canvas.hidden = true;
  let model = null, now = 0, w = 0, pending = 0;
  const redraw = () => {
    pending ||= requestAnimationFrame(draw);
  };
  const sizing = new ResizeObserver(([e]) => {
    w = e.contentRect.width;
    redraw();
  });
  sizing.observe(canvas);
  const theme = new MutationObserver(redraw); // the colors follow the theme, as the ball plot's do
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  const system = globalThis.matchMedia?.('(prefers-color-scheme: dark)');
  system?.addEventListener('change', redraw);

  function draw() {
    pending = 0;
    if (!w || !model)
      return;
    const dpr = window.devicePixelRatio || 1, css = getComputedStyle(document.documentElement);
    const tok = (n) => css.getPropertyValue(n).trim();
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(height * dpr);
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.font = `${tok('--text-chart')} ${tok('--font-mono')}`;
    const { T1 } = model;
    const x = (s) => L + (s / T1) * (w - L - R), xb = (b) => L + ((b + 0.5) / BINS) * (w - L - R);
    const hh = (height - T - B - GAP) / 2;
    model.strips.forEach((st, k) => {
      const y0 = T + k * (hh + GAP);
      paintFrame(g, tok, st, w, y0, hh);
      st.axes.forEach((bn, a) => paintBins(g, tok(AXES[a]), bn, xb, yOf(st, y0, hh)));
    });
    g.textBaseline = 'alphabetic';
    g.textAlign = 'left';
    g.fillStyle = tok('--panel-muted');
    g.fillText('0', L, height - 3);
    g.textAlign = 'right';
    g.fillText(`${T1.toFixed(1)} s`, w - R, height - 3);
    g.strokeStyle = tok('--panel-ink');
    g.lineWidth = 1;
    g.beginPath();
    g.moveTo(x(now), T);
    g.lineTo(x(now), height - B);
    g.stroke();
  }

  const seek = (e) => {
    if (!model)
      return;
    const r = canvas.getBoundingClientRect();
    onSeek(Math.min(model.T1, Math.max(0, ((e.clientX - r.left - L) / (r.width - L - R)) * model.T1)));
  };
  canvas.addEventListener('pointerdown', (e) => {
    canvas.setPointerCapture(e.pointerId);
    seek(e);
  });
  canvas.addEventListener('pointermove', (e) => {
    if (e.buttons)
    seek(e);
  });

  return {
    root: canvas,
    load(run) {
      model = imuModel(run);
      canvas.hidden = !model;
      redraw();
    },
    at(s) {
      now = s;
      redraw();
    },
    dispose() {
      sizing.disconnect();
      theme.disconnect();
      system?.removeEventListener('change', redraw);
      cancelAnimationFrame(pending);
      pending = 0;
    },
  };
}
