// Size: 158 lines, over the 150 target (kept whole): timeChart is one painter over the canvas, the feed and the spec (axes, gutters, bands, dots); its helpers share the same geometry constants, so a split would pass them across modules.
// Every time chart on the control page is one of these: a canvas in a dark
// panel that says what it plots (spec) and nothing about how. They share one
// feed — the history (one sample per host frame), its clock (the newest
// sample's t) and the window (the last `span` s, the top bar's WINDOW) — so a
// moment sits at the same x on every chart. The arithmetic is
// web/control/chart/timeaxis.js's; drawing waits for the next animation frame, happens at
// most once a frame for all of them, skips a chart not shown (no size), and
// reads no layout (sizes come from a ResizeObserver).
//
// spec: {unit, range: [lo, hi] | {floor} | {sym} (timeaxis scaler), ticks:
// [values] | (lo, hi) -> [values] (default: the range's ends and 0 inside it),
// bands: [[lo, hi]] (shaded: limits), series: [{get(sample) -> number |
// null (unknown: the line breaks), color: '--token', dash (a target: dashed;
// actual: solid), label(sample) -> text (its value now, at the right end)}],
// gap: s (a line breaks where two samples are further apart: a timeline of
// measurements, not frames), dots: true (each sample marked)}. The right
// gutter fits the end labels (at least LBL px).
import { first, history, scaler, spread, stride } from './timeaxis.js';
import { sigText } from '../units.js';
import { token } from 'hwc/shared/tokens.js';
import { policy } from '../policy.js';

const LBL = 46; // px: the right gutter's least width, the values now
const GUT = 30; // px: the left gutter, the tick labels (right-aligned)
const PAD = 7; // px above the top tick and below the bottom one
const LINE = 11; // px between two end labels

// an axis tick's label: three significant digits; a tick that is not finite is the dash
export const tickLabel = (v) => sigText(v, 3);

// span: the default window shown, s (policy.chart.feedSpanS); keep: s of history held (timeaxis SPAN_MAX unless a chart shows longer: the vision calibration's session)
/** @param {number} [span] a default window (s); @param {number} [keep] */
export function makeFeed(span = policy.chart.feedSpanS, keep = undefined) {
  const hist = history(keep), charts = new Set(), spans = new Set();
  let pending = 0;
  function frame() {
    pending = 0;
    for (const c of charts)
      c.draw(token);
  }
  const redraw = () => {
    pending ||= requestAnimationFrame(frame);
  };
  document.fonts?.ready.then(redraw);
  return {
    hist,
    span: () => span,
    setSpan(s) {
      span = s;
      spans.forEach((f) => f(s));
      redraw();
    },
    onSpan: (f) => spans.add(f),
    push(sample) {
      hist.push(sample);
      redraw();
    },
    clear() {
      hist.clear();
      redraw();
    },
    redraw,
    add(c) {
      charts.add(c);
      redraw();
    },
    remove(c) {
      charts.delete(c);
    },
  };
}

// A chart on `canvas` (sized by its box: CSS) fed by `feed`.
export function timeChart(canvas, feed, spec) {
  let w = 0, h = 0, scale = scaler(spec.range), range = spec.range, t1 = null;
  const sizing = new ResizeObserver(([e]) => {
    ({ width: w, height: h } = e.contentRect);
    feed.redraw();
  });
  sizing.observe(canvas);

  function draw(token) {
    if (!w || !h)
      return; // not shown (another size, a hidden window)
    const dpr = window.devicePixelRatio || 1, W = Math.round(w * dpr), H = Math.round(h * dpr);
    if (canvas.width !== W || canvas.height !== H) {
      canvas.width = W;
      canvas.height = H;
    }
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    const buf = feed.hist.buf, span = feed.span();
    g.font = `${token('--text-chart')} ${token('--font-mono')}`;
    const last = buf[buf.length - 1];
    const ends = last ? spec.series.filter((s) => s.label && Number.isFinite(s.get(last))) : [];
    const gutter = Math.max(LBL, ...ends.map((s) => g.measureText(s.label(last)).width + 10)); // (the labels are never clipped)
    const x0 = GUT, x1 = w - gutter;
    const now = buf.length ? buf[buf.length - 1].t : 0;
    // a new run, or a range the spec changed (spec.range is read each draw): the scale starts afresh
    if ((t1 !== null && now < t1) || spec.range !== range)
      scale = scaler(range = spec.range);
    t1 = now;
    const i0 = buf.length ? first(buf, now, span) : 0;
    const k = stride(buf.length - i0, x1 - x0);
    const values = function* () {
      for (let i = i0; i < buf.length; i += k)
      for (const s of spec.series)
      yield s.get(buf[i]);
    };
    const [lo, hi] = scale(values(), now);
    const y = (v) => PAD + (h - 2 * PAD) * (1 - (v - lo) / (hi - lo));
    const X = (t) => x1 - ((now - t) / span) * (x1 - x0);
    const geo = { x0, x1, y, X, lo, hi, buf, i0, k, last, ends };

    paintAxes(g, token, geo);
    if (!buf.length)
      return;
    paintSeries(g, token, geo);
    paintEnds(g, token, geo);
  }
  // the bands (a red wash past each limit), the grid lines at the ticks and the unit
  function paintAxes(g, token, { x0, x1, y, lo, hi }) {
    g.textBaseline = 'middle';
    for (const [a, b] of spec.bands ?? []) {
      g.fillStyle = token('--red');
      g.globalAlpha = 0.1;
      const ya = y(Math.max(lo, Math.min(hi, a))), yb = y(Math.max(lo, Math.min(hi, b)));
      g.fillRect(x0, Math.min(ya, yb), x1 - x0, Math.abs(ya - yb));
      g.globalAlpha = 1;
    }
    const ticks = typeof spec.ticks === 'function' ? spec.ticks(lo, hi) : spec.ticks ?? (lo < 0 && hi > 0 ? [lo, 0, hi] : [lo, hi]);
    g.strokeStyle = token('--panel-grid');
    g.fillStyle = token('--panel-muted');
    g.lineWidth = 1;
    g.textAlign = 'right';
    for (const v of ticks) {
      const yy = Math.round(y(v)) + 0.5;
      g.beginPath();
      g.moveTo(x0, yy);
      g.lineTo(x1, yy);
      g.stroke();
      g.fillText(tickLabel(v), x0 - 6, yy);
    }
    if (spec.unit) {
      g.textAlign = 'left';
      g.fillText(spec.unit, x0 + 4, PAD + 1);
    }
  }
  // the lines, clipped to the plot area
  function paintSeries(g, token, geo) {
    g.save();
    g.beginPath();
    g.rect(geo.x0, 0, geo.x1 - geo.x0, h);
    g.clip();
    g.lineJoin = 'round';
    for (const s of spec.series)
      strokeSeries(g, token, s, geo);
    g.restore();
  }
  // one series: its colour and dash; a gap where the spec's gap is passed; the dots on request. The newest sample always ends the line.
  function strokeSeries(g, token, s, { buf, i0, k, X, y }) {
    g.strokeStyle = token(s.color);
    g.lineWidth = s.dash ? 1.1 : 1.6;
    g.globalAlpha = s.dash ? 0.85 : 1;
    g.setLineDash(s.dash ? [4, 3] : []);
    g.beginPath();
    let pen = false, tp = -Infinity;
    const pts = [];
    const at = (b) => {
      const v = s.get(b);
      if (v == null || !Number.isFinite(v)) {
        pen = false;
        return;
      }
      if (pen && !(spec.gap && b.t - tp > spec.gap))
        g.lineTo(X(b.t), y(v)); else
        g.moveTo(X(b.t), y(v));
      pen = true;
      tp = b.t;
      if (spec.dots)
        pts.push([X(b.t), y(v)]);
    };
    for (let i = i0; i < buf.length; i += k)
      at(buf[i]);
    if ((buf.length - 1 - i0) % k)
      at(buf[buf.length - 1]); // the newest sample always ends the line (once)
    g.stroke();
    if (pts.length) {
      g.fillStyle = token(s.color);
      for (const [px, py] of pts) {
        g.beginPath();
        g.arc(px, py, 2, 0, 2 * Math.PI);
        g.fill();
      }
    }
  }
  // each series' label at the right gutter, spread so none overlaps another
  function paintEnds(g, token, { x1, y, lo, hi, last, ends }) {
    const ys = spread(ends.map((s) => y(Math.max(lo, Math.min(hi, s.get(last))))), LINE, 5, h - 5);
    g.textAlign = 'left';
    ends.forEach((s, i) => {
      g.fillStyle = token(s.color);
      g.fillText(s.label(last), x1 + 6, ys[i]);
    });
  }
  // the chart leaves its feed (drawn no more) and stops watching its size; the feed's frame loop is shared, so no listener of its own
  const chart = { draw, dispose() {
    sizing.disconnect();
    feed.remove(chart);
  } };
  feed.add(chart);
  return chart;
}

