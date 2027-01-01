// The Pose · Cranks panel (dark): the platform's six axes over time, or its
// six cranks — a toggle in the title. Each axis (leg) its own hue
// (hwc/web/look/tokens.css --pose-*, --leg*); the target dashed (the ghost: the
// operator's or the host's), the actual solid (the encoders: FK for the pose).
// Pose from home (hello.home), mm and deg, scales automatic and symmetric;
// cranks in degrees, each in its own sense (odd legs mirrored, so one pair of
// limit bands holds: web/shared/crank.js crankSense) against the motion space's
// crank limits (motion_space JSON crank, shaded past them). Sizes: s, the
// values now; h, the charts at half width; m, full width; l, taller.
import { setVar } from 'hwc/control/style.js';
import { LEGS } from '../common.js';
import { crankDeg, crankSense } from '../../shared/crank.js';
import { timeChart } from 'hwc/control/chart/timechart.js';
import { el, num, put, seg } from 'hwc/control/ui.js';
import { AXIS_NAMES as AXES } from 'hwc/control/axes.js';
const SHORT = ['x', 'y', 'z', 'rol', 'pit', 'yaw'];
const H = { s: 0, h: 190, m: 190, l: 250 }; // px: the charts' height per size
const NOTE = { pose: 'from home · mm, °', cranks: 'θ ° · 0 out, 90 up · shaded: past the limits' };
const chart = () => {
  const c = el('canvas');
  return { canvas: c, box: el('div', { class: 'chart' }, c) };
};

// feed: the charts' (samples {t, goal, pose, q, qTarget}). The crank limits and restDeg come with hello (limits(limits, restDeg):
// [{min, max}] deg per leg | null, and the rest angle; both present or the cranks are unknown: no bands, an automatic scale, no
// angle from a guessed sense/rest), so they are the session's, not a file fetched at boot.
export function timelinePanel(desk, feed) {
  let home = [0, 0, 0, 0, 0, 0], view = 'pose';
  let sense = null, rest = null; // hello's crankSense(limits) and restDeg; the cranks are shown as θ = rest − own (0° out, 90° up), unknown until both arrive
  /** @type {{ range: import('hwc/control/chart/timeaxis.js').Range, ticks: number[] | undefined, bands: number[][] }} */
  const cs = { range: { sym: 30 }, ticks: undefined, bands: [] }; // the crank chart's axis, from the limits
  const rel = (p, k) => (p ? p[k] - home[k] : null);
  const own = (q, i) => (sense ? crankDeg(q, i, sense, rest) : null);
  const series = (ks, get, color) => ks.flatMap((k) => [
    { get: (b) => get(b, k, 'target'), color: color(k), dash: true },
    { get: (b) => get(b, k, 'actual'), color: color(k), label: (b) => `${SHORT[k]} ${num(get(b, k, 'actual'), 1)}` }]);
  const pose = (b, k, which) => rel(which === 'target' ? b.goal : b.pose, k);
  const axis = (k) => `--pose-${AXES[k]}`;
  const trans = chart(), rot = chart(), crank = chart();
  timeChart(trans.canvas, feed, { unit: 'mm', range: { sym: 5 }, series: series([0, 1, 2], pose, axis) });
  timeChart(rot.canvas, feed, { unit: '°', range: { sym: 5 }, series: series([3, 4, 5], pose, axis) });
  timeChart(crank.canvas, feed, {
    unit: '°', get range() {
      return cs.range;
    }, get ticks() {
      return cs.ticks;
    }, get bands() {
      return cs.bands;
    },
    series: LEGS.flatMap((i) => [
      { get: (b) => own(b.qTarget, i), color: `--leg${i}`, dash: true },
      { get: (b) => own(b.q, i), color: `--leg${i}`, label: (b) => `L${i} ${num(own(b.q, i), 0)}` }]),
  });

  const vpose = el('div', { class: 'vpose', 'data-min': 'h' }, trans.box, rot.box);
  const vcranks = el('div', { class: 'vcranks', 'data-min': 'h', hidden: '' }, crank.box);
  const vals = el('div', { class: 'vals', 'data-only': 's' });
  const cells = LEGS.map(() => {
    const dot = el('i', { class: 'dot' }), name = el('em', {}, dot, ''), v = el('b', {}, '–');
    vals.append(el('span', {}, name, v));
    return { dot, name, v };
  });
  const note = el('span', { class: 'note-t', 'data-min': 'm' }, NOTE.pose);
  const views = seg({ options: [{ id: 'pose', label: 'Pose', refire: true }, { id: 'cranks', label: 'Cranks', refire: true }],
    value: 'pose', look: 'dark', onChange: (v) => show(v), label: 'Pose or Cranks' }); // a re-press redraws
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const keys = el('span', { 'data-min': 'm', class: 'keys' }, el('span', { class: 'key' }, el('i', { class: 'dash' }), 'target'),
    el('span', { class: 'key' }, el('i'), 'actual'));

  const sized = (s) => {
    setVar(vpose, '--stack-h', `${H[s] ?? 0}px`);
    setVar(vcranks, '--stack-h', `${H[s] ?? 0}px`);
    feed.redraw();
  };
  desk.add({ id: 'time', kind: 'panel', title: 'Pose · Cranks', nameWhenOpen: false, sizes: ['s', 'h', 'm', 'l'],
    widths: { s: 380, h: 450, m: 900, l: 900 }, head: [mini, views.root, note], end: [keys], body: [vals, vpose, vcranks], sized });
  function show(v) {
    view = v;
    views.set(v);
    vpose.hidden = v !== 'pose';
    vcranks.hidden = v !== 'cranks';
    put(note, NOTE[v]);
    labels();
    feed.redraw();
  }
  function labels() {
    cells.forEach((c, k) => {
      setVar(c.dot, '--dot-ink', `var(${view === 'pose' ? axis(k) : `--leg${k}`})`);
      c.name.lastChild.textContent = view === 'pose' ? AXES[k] : `L${k}`;
    });
  }
  labels();

  return {
    home: (h) => {
      home = [...h];
    },
    limits(limits, restDeg) {
      const known = !!limits && Number.isFinite(restDeg); // either missing: sense/rest unknown, no angle from a guess
      rest = known ? restDeg : null;
      sense = known ? crankSense(limits) : null;
      const lo = known ? rest - sense.hi : 0, hi = known ? rest - sense.lo : 0; // θ = rest − own: the limits swap
      const pad = known ? 0.12 * (hi - lo) : 0;
      cs.range = known ? [lo - pad, hi + pad] : { sym: 30 };
      cs.ticks = known ? [lo, 0, 90, hi].filter((t) => t >= lo && t <= hi) : undefined;
      cs.bands = known ? [[lo - pad, lo], [hi, hi + pad]] : [];
      feed.redraw();
    },
    // every frame: the S size's values and the collapsed title's lag
    update(b, lag) {
      cells.forEach((c, k) => put(c.v, view === 'pose' ? num(rel(b.pose, k), 1) : num(own(b.q, k), 1)));
      put(mini, lag == null ? '' : `lag ${num(lag, 3)} mm`);
    },
  };
}
