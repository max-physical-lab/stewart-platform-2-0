// The Pose · Cranks panel (dark): the platform's six axes over time, or its
// six cranks — a toggle in the title. Each axis (leg) its own hue
// (look/tokens.css --pose-*, --leg*); the target dashed (the ghost: the
// operator's or the host's), the actual solid (the encoders: FK for the pose).
// Pose from home (hello.home), mm and deg, scales automatic and symmetric;
// cranks in degrees, each in its own sense (odd legs mirrored, so one pair of
// limit bands holds: chart/timeaxis.js crankSense) against the motion space's
// crank limits (motion_space.json crank, shaded past them). Sizes: s, the
// values now; h, the charts at half width; m, full width; l, taller.
import { LEGS } from '../common.js';
import { DEG_PER_RAD } from '../../shared/units.js';
import { crankSense } from '../chart/timeaxis.js';
import { timeChart } from '../chart/timechart.js';
import { num } from 'hwc/ui/format.js';
import { el, put } from '../ui.js';

const AXES = ['x', 'y', 'z', 'roll', 'pitch', 'yaw'];
const SHORT = ['x', 'y', 'z', 'rol', 'pit', 'yaw'];
const H = { s: 0, h: 190, m: 190, l: 250 }; // px: the charts' height per size
const NOTE = { pose: 'from home · mm, °', cranks: 'θ ° · 0 out, 90 up · shaded: past the limits' };
const chart = () => { const c = el('canvas'); return { canvas: c, box: el('div', { class: 'chart' }, c) }; };

// feed: the charts' (samples {t, goal, pose, q, qTarget}). The crank limits come with hello (limits(): [{min, max}] deg
// per leg | null: no bands, an automatic scale), so they are the session's, not a file fetched at boot.
export function timelinePanel(desk, feed) {
  let home = [0, 0, 0, 0, 0, 0], view = 'pose';
  let sense = { sign: [1, 1, 1, 1, 1, 1] }, rest = 0; // rest: hello's restDeg; the cranks are shown as θ = rest − own (0° out, 90° up)
  /** @type {{ range: number[] | { sym: number }, ticks: number[] | undefined, bands: number[][] }} */
  const cs = { range: { sym: 30 }, ticks: undefined, bands: [] }; // the crank chart's axis, from the limits
  const rel = (p, k) => (p ? p[k] - home[k] : null);
  const own = (q, i) => (q ? rest - sense.sign[i] * q[i] * DEG_PER_RAD : null);
  const series = (ks, get, color) => ks.flatMap((k) => [
    { get: (b) => get(b, k, 'target'), color: color(k), dash: true },
    { get: (b) => get(b, k, 'actual'), color: color(k), label: (b) => `${SHORT[k]} ${num(get(b, k, 'actual'), 1)}` }]);
  const pose = (b, k, which) => rel(which === 'target' ? b.goal : b.pose, k);
  const axis = (k) => `--pose-${AXES[k]}`;
  const trans = chart(), rot = chart(), crank = chart();
  timeChart(trans.canvas, feed, { unit: 'mm', range: { sym: 5 }, series: series([0, 1, 2], pose, axis) });
  timeChart(rot.canvas, feed, { unit: '°', range: { sym: 5 }, series: series([3, 4, 5], pose, axis) });
  timeChart(crank.canvas, feed, {
    unit: '°', get range() { return cs.range; }, get ticks() { return cs.ticks; }, get bands() { return cs.bands; },
    series: [0, 1, 2, 3, 4, 5].flatMap((i) => [
      { get: (b) => own(b.qTarget, i), color: `--leg${i}`, dash: true },
      { get: (b) => own(b.q, i), color: `--leg${i}`, label: (b) => `L${i} ${num(own(b.q, i), 0)}` }]),
  });

  const vpose = el('div', { class: 'vpose', 'data-min': 'h' }, trans.box, rot.box);
  const vcranks = el('div', { class: 'vcranks', 'data-min': 'h', hidden: '' }, crank.box);
  const vals = el('div', { class: 'vals', 'data-only': 's' });
  const cells = [0, 1, 2, 3, 4, 5].map(() => { const dot = el('i', { class: 'dot' }), name = el('em', {}, dot, ''), v = el('b', {}, '–');
    vals.append(el('span', {}, name, v)); return { dot, name, v }; });
  const note = el('span', { class: 'note-t', 'data-min': 'm' }, NOTE.pose);
  const buttons = ['pose', 'cranks'].map((v) => el('button', { 'data-v': v, class: v === 'pose' ? 'on' : '' }, v === 'pose' ? 'Pose' : 'Cranks'));
  const seg = el('span', { class: 'seg dark' }, ...buttons);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const keys = el('span', { 'data-min': 'm', class: 'keys' }, el('span', { class: 'key' }, el('i', { class: 'dash' }), 'target'),
    el('span', { class: 'key' }, el('i'), 'actual'));

  const sized = (s) => {
    vpose.style.height = vcranks.style.height = `${H[s] ?? 0}px`;
    feed.redraw();
  };
  desk.add({ id: 'time', kind: 'panel', title: 'Pose · Cranks', nameWhenOpen: false, sizes: ['s', 'h', 'm', 'l'],
    widths: { s: 380, h: 450, m: 900, l: 900 }, head: [mini, seg, note], end: [keys], body: [vals, vpose, vcranks], sized });
  function show(v) {
    view = v;
    buttons.forEach((b) => b.classList.toggle('on', b.dataset.v === v));
    vpose.hidden = v !== 'pose';
    vcranks.hidden = v !== 'cranks';
    put(note, NOTE[v]);
    labels();
    feed.redraw();
  }
  seg.addEventListener('click', (e) => { const v = /** @type {Element} */ (e.target).closest('button')?.dataset.v; if (v) show(v); });
  function labels() {
    cells.forEach((c, k) => {
      c.dot.style.background = `var(${view === 'pose' ? axis(k) : `--leg${k}`})`;
      c.name.lastChild.textContent = view === 'pose' ? AXES[k] : `L${k}`;
    });
  }
  labels();

  return {
    home: (h) => { home = [...h]; },
    limits(limits, restDeg = 0) {
      rest = restDeg;
      sense = limits ? crankSense(limits) : { sign: [1, 1, 1, 1, 1, 1] };
      const lo = limits ? rest - sense.hi : 0, hi = limits ? rest - sense.lo : 0; // θ = rest − own: the limits swap
      const pad = limits ? 0.12 * (hi - lo) : 0;
      cs.range = limits ? [lo - pad, hi + pad] : { sym: 30 };
      cs.ticks = limits ? [lo, 0, 90, hi].filter((t) => t >= lo && t <= hi) : undefined;
      cs.bands = limits ? [[lo - pad, lo], [hi, hi + pad]] : [];
      feed.redraw();
    },
    // every frame: the S size's values and the collapsed title's lag
    update(b, lag) {
      cells.forEach((c, k) => put(c.v, view === 'pose' ? num(rel(b.pose, k), 1) : num(own(b.q, k), 1)));
      put(mini, lag == null ? '' : `lag ${num(lag, 3)} mm`);
    },
  };
}
