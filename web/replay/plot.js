// The run at a glance (dark panel): the ball's distance from the target
// against time, the truth (sky) and the host's estimate (amber), the settle
// band, a tick per camera frame the host read, and a cursor at the playback
// time. Click or drag on it to seek. Colors are hwc/web/look/tokens.css tokens.
// The plate IMU's strips (web/replay/imu.js) are a canvas of their own under it (`imuRoot`), on the same time axis and cursor.
import { nice } from '../control/chart/timeaxis.js';
import { imuPlot } from './imu.js';

// The settle band is the run's own meta.settle_mm (host/served/tape_export.py run_doc). A run recorded before that has none, and draws no
// band: the number is not copied into the page. The axis floor (10 mm) does not depend on the band.
// onSeek(t): a click or drag at time t (s).
export function runPlot({ height = 150, onSeek = (..._a) => {} } = {}) {
  const imu = imuPlot({ onSeek });
  const canvas = document.createElement('canvas');
  canvas.style.height = `${height}px`;
  canvas.style.cursor = 'ew-resize';
  let run = null, now = 0, w = 0, pending = 0;
  const redraw = () => {
    pending ||= requestAnimationFrame(draw);
  };
  const sizing = new ResizeObserver(([e]) => {
    w = e.contentRect.width;
    redraw();
  });
  sizing.observe(canvas);
  // the colors follow the theme (<html data-theme>) and the system: a redraw reads the tokens afresh
  const theme = new MutationObserver(redraw);
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  const system = globalThis.matchMedia?.('(prefers-color-scheme: dark)');
  system?.addEventListener('change', redraw);
  const L = 30, R = 6, T = 14, B = 16;

  const dist = (xy) => (xy[0] === null ? null : Math.hypot(xy[0] - run.target[0], xy[1] - run.target[1]));
  function draw() {
    pending = 0;
    if (!w || !run)
      return;
    const dpr = window.devicePixelRatio || 1, h = height, css = getComputedStyle(document.documentElement);
    const tok = (n) => css.getPropertyValue(n).trim();
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const t = run.t, T1 = t[t.length - 1], band = run.settle_mm;
    const top = nice(Math.max(10, ...run.truth.map(dist))); // 10 mm floor: the axis as it was, whatever the run's band
    const x = (s) => L + (s / T1) * (w - L - R), y = (v) => T + (1 - v / top) * (h - T - B);
    g.font = `${tok('--text-chart')} ${tok('--font-mono')}`;
    g.fillStyle = tok('--panel-muted');
    g.fillText(`${top} mm`, 0, T - 3);
    g.fillText('0', L - 10, h - B);
    g.fillText(`${T1.toFixed(1)} s`, w - R - 28, h - 3);
    g.fillStyle = tok('--panel-grid');
    if (band != null)
      g.fillRect(L, y(band), w - L - R, y(0) - y(band)); // the settle band
    g.strokeStyle = tok('--panel-line');
    g.strokeRect(L, T, w - L - R, h - T - B);
    g.fillStyle = tok('--panel-muted');
    for (const f of run.frames)
      g.fillRect(x(f[1]), h - B, 1, 3); // when each frame reached the host
    for (const [key, color] of [['truth', '--sky'], ['est', '--amber']]) {
      g.strokeStyle = tok(color);
      g.lineWidth = 1.5;
      g.beginPath();
      let pen = false;
      run[key].forEach((xy, i) => {
        const d = dist(xy);
        if (d === null) {
          pen = false;
          return;
        }
        if (pen)
          g.lineTo(x(t[i]), y(Math.min(d, top))); else
          g.moveTo(x(t[i]), y(Math.min(d, top)));
        pen = true;
      });
      g.stroke();
    }
    g.strokeStyle = tok('--panel-ink');
    g.lineWidth = 1;
    g.beginPath();
    g.moveTo(x(now), T);
    g.lineTo(x(now), h - B);
    g.stroke();
  }

  const seek = (e) => {
    if (!run)
      return;
    const r = canvas.getBoundingClientRect(), T1 = run.t[run.t.length - 1];
    onSeek(Math.min(T1, Math.max(0, ((e.clientX - r.left - L) / (r.width - L - R)) * T1)));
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
    imuRoot: imu.root, load: (r) => {
      run = r;
      redraw();
    }, loadImu: (r) => imu.load(r), // (the IMU's strips: shown for a run with its series)
    at: (s) => {
      now = s;
      redraw();
      imu.at(s);
    },
    dispose() { // the observers go; a frame not yet drawn is dropped
      sizing.disconnect();
      theme.disconnect();
      system?.removeEventListener('change', redraw);
      cancelAnimationFrame(pending);
      pending = 0;
      imu.dispose();
    },
  };
}
