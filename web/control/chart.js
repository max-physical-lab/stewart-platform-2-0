// Scrolling strip chart for the dark instrument panels: the last `span`
// seconds of a few series on one autoscaled axis (from 0, so error-like
// magnitudes read at a glance). Colors are token names (look/tokens.css),
// read when the chart is laid out (the panel tokens are the same in both
// themes); drawing waits for the next animation frame, happens at most once
// per frame, and reads no layout (the width comes from a ResizeObserver).
// The scale grows at once but shrinks only after it has been bigger than the
// data need for HOLD seconds (then to what they need): an axis flipping
// between 5 and 10 at every bump is noise. A reset starts it afresh.
const HOLD = 1; // s of data time
const nice = (x) => { // 1, 2, 5 × 10ⁿ at or above x
  const p = 10 ** Math.floor(Math.log10(x)), m = x / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p;
};

// series: [{color: '--token'}] (legends live in the panel title; a value
// that is not a finite number is unknown: the line breaks there); floor:
// smallest full-scale value.
export function stripChart({ series, span = 4, height = 112, floor = 0.1, unit = '' }) {
  const canvas = document.createElement('canvas');
  canvas.style.height = `${height}px`;
  const data = []; // [t, v0, v1, …]
  let pending = 0, w = 0, token = null, scale = 0, below = null; // below: data time the data fell under scale
  const redraw = () => { pending ||= requestAnimationFrame(draw); };
  const clear = () => { data.length = 0; scale = 0; below = null; };
  const restyle = () => {
    const css = getComputedStyle(document.documentElement), at = new Map();
    token = (n) => { if (!at.has(n)) at.set(n, css.getPropertyValue(n).trim()); return at.get(n); };
  };
  new ResizeObserver(([e]) => { w = e.contentRect.width; restyle(); redraw(); }).observe(canvas); // idle charts follow the layout too
  document.fonts?.ready.then(redraw); // and the webfont once it arrives

  function draw() {
    pending = 0;
    const dpr = window.devicePixelRatio || 1, h = height;
    if (!w || !token) return;
    const W = Math.round(w * dpr), H = Math.round(h * dpr);
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    const t1 = data.length ? data[data.length - 1][0] : 0, t0 = t1 - span;
    const want = nice(Math.max(floor, ...data.flatMap((r) => r.slice(1).filter(Number.isFinite).map(Math.abs))));
    if (want >= scale || !data.length) below = null;
    else if (below === null) below = t1;
    if (below === null || t1 - below >= HOLD) { scale = want; below = null; }
    const top = scale;
    // plot box: unit above the axis labels (left), seconds before now below
    const L = 30, R = 4, T = 16, B = 14, pw = w - L - R, x = (t) => L + ((t - t0) / span) * pw;
    const y = (v) => T + (1 - v / top) * (h - T - B);
    g.font = `${token('--text-chart')} ${token('--font-chart')}`;
    g.textBaseline = 'middle';
    g.fillStyle = token('--panel-muted');
    g.strokeStyle = token('--panel-grid');
    g.lineWidth = 1;
    g.fillText(unit, 2, 6);
    for (const f of [0, 0.5, 1]) {
      const yy = Math.round(y(top * f)) + 0.5;
      g.beginPath(); g.moveTo(L, yy); g.lineTo(w - R, yy); g.stroke();
      g.fillText(`${+(top * f).toPrecision(2)}`, 2, yy);
    }
    g.textAlign = 'center';
    for (let k = 0; k <= span; k++) { // a line per second, labelled by its age
      const xx = Math.round(L + (k / span) * pw) + 0.5;
      g.beginPath(); g.moveTo(xx, T); g.lineTo(xx, h - B); g.stroke();
      g.fillText(k === span ? '0 s' : `−${span - k}`, Math.min(xx, w - R - 10), h - 6);
    }
    g.textAlign = 'start';
    g.lineJoin = 'round';
    series.forEach((s, k) => {
      g.strokeStyle = token(s.color);
      g.lineWidth = 1.5;
      g.beginPath();
      let pen = false; // a value that is not a number (unknown) lifts it
      for (const r of data) {
        const v = r[k + 1];
        if (!Number.isFinite(v)) { pen = false; continue; }
        if (pen) g.lineTo(x(r[0]), y(Math.abs(v))); else g.moveTo(x(r[0]), y(Math.abs(v)));
        pen = true;
      }
      g.stroke();
    });
  }

  return {
    root: canvas,
    // a sample at time t (s); time going back (a replay looping) restarts the chart
    push(t, values) {
      if (data.length && t < data[data.length - 1][0]) clear();
      data.push([t, ...values]);
      while (data.length && data[0][0] < t - span) data.shift();
      redraw();
    },
    reset() { clear(); redraw(); },
  };
}
