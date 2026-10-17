// Scrolling strip chart for the dark instrument panels: the last `span`
// seconds of a few series on one autoscaled axis (from 0, so error-like
// magnitudes read at a glance). Colors are token names (look/tokens.css),
// read when drawing so a theme change applies; drawing waits for the next
// animation frame and happens at most once per frame.
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const nice = (x) => { // 1, 2, 5 × 10ⁿ at or above x
  const p = 10 ** Math.floor(Math.log10(x)), m = x / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p;
};

// series: [{color: '--token'}] (legends live in the panel title); floor:
// smallest full-scale value.
export function stripChart({ series, span = 4, height = 112, floor = 0.1, unit = '' }) {
  const canvas = document.createElement('canvas');
  canvas.style.height = `${height}px`;
  const data = []; // [t, v0, v1, …]
  let pending = 0;

  function draw() {
    pending = 0;
    const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = height;
    if (!w) return;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    const t1 = data.length ? data[data.length - 1][0] : 0, t0 = t1 - span;
    const top = nice(Math.max(floor, ...data.flatMap((r) => r.slice(1).map(Math.abs))));
    const L = 34, R = 4, T = 6, B = 14, x = (t) => L + ((t - t0) / span) * (w - L - R);
    const y = (v) => T + (1 - v / top) * (h - T - B);
    g.font = '10px ui-monospace, Menlo, monospace';
    g.fillStyle = token('--panel-muted');
    g.strokeStyle = token('--panel-grid');
    g.lineWidth = 1;
    for (const f of [0, 0.5, 1]) {
      const yy = Math.round(y(top * f)) + 0.5;
      g.beginPath(); g.moveTo(L, yy); g.lineTo(w - R, yy); g.stroke();
      g.fillText(`${+(top * f).toPrecision(2)}`, 2, yy + 3);
    }
    g.fillText(`${unit}  −${span} s`, L, h - 2);
    series.forEach((s, k) => {
      g.strokeStyle = token(s.color);
      g.lineWidth = 1.5;
      g.beginPath();
      data.forEach((r, i) => (i ? g.lineTo(x(r[0]), y(Math.abs(r[k + 1]))) : g.moveTo(x(r[0]), y(Math.abs(r[k + 1])))));
      g.stroke();
    });
  }

  return {
    root: canvas,
    // a sample at time t (s); time going back (a replay looping) restarts the chart
    push(t, values) {
      if (data.length && t < data[data.length - 1][0]) data.length = 0;
      data.push([t, ...values]);
      while (data.length && data[0][0] < t - span) data.shift();
      pending ||= requestAnimationFrame(draw);
    },
    reset() { data.length = 0; pending ||= requestAnimationFrame(draw); },
  };
}
