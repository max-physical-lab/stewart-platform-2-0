// Drives and Tracking (dark panels, read-only; amber = target / command,
// sky = actual).
// Drives: each leg's motor load, the peak |torque| as a share of the drive's
// ceiling at the speed it ran (frame sim.load, since the last frame: only a
// simulator has it, a real drive shows –), with a tick at the share the
// planner may use (hello.torqueShare); larger, its chart against the fastest
// motor's speed as a share of the cap (hello.rpmMax). Collapsed: the peak
// and its leg, red past the planner's share.
// Tracking: how far the machine is from its target (to target) and behind
// its command (lag): mm, and the largest angle off (deg); small, the numbers;
// larger, the mm over time (one unit per chart: the angles stay in numbers)
// and each leg's crank lag (panels/legbars.js).
import { LEGS } from '../common.js';
import { timeChart } from '../chart/timechart.js';
import { legBars } from './legbars.js';
import { UNKNOWN, el, num, put, round } from '../ui.js';

const LAG_SCALE = 5; // deg: a crank lag bar's full width (clipped past it; the number says)
const key = (color, text) => el('span', { class: 'key', style: `color: var(${color})` }, el('i'), text);
const chartBox = (height) => { const c = el('canvas'); return { canvas: c, box: el('div', { class: 'chart', 'data-min': 'm', style: `height:${height}px` }, c) }; };

export function meter(label, limit) {
  const fill = el('div', { class: 'fill' }), val = el('span', { class: 'val' }, '–');
  let width = '', cls = '';
  const tick = el('div', { class: 'tick', style: `left:${100 * limit}%` });
  const root = el('div', { class: 'meter' }, el('span', { class: 'muted' }, label), el('div', { class: 'track' }, fill, tick), val);
  return {
    root,
    limit: (f) => { tick.style.left = `${100 * f}%`; },
    set(f, text, alarm) {
      const known = Number.isFinite(f); // an unknown fraction: an empty fill and the dash, never NaN%
      const w = `${known ? round(Math.min(100, Math.max(0, 100 * f)), 1) : 0}%`;
      if (w !== width) fill.style.width = width = w;
      const c = alarm ? 'fill alarm' : 'fill';
      if (c !== cls) fill.className = cls = c;
      put(val, known ? text : UNKNOWN);
    },
  };
}

// feed: the charts' (samples {t, loadMax %, wMax %}); limits: hello's {rpmMax, torqueShare} (configure: every hello's)
export function drivesPanel(desk, feed, { rpmMax, torqueShare }) {
  const meters = LEGS.map((i) => meter(`τ L${i}`, torqueShare));
  const omega = key('--sky', '');
  const load = chartBox(64);
  timeChart(load.canvas, feed, { unit: '%', range: [0, 100], ticks: [0, 100], series: [
    { get: (b) => b.loadMax, color: '--amber', label: (b) => num(b.loadMax, 0) },
    { get: (b) => b.wMax, color: '--sky', label: (b) => num(b.wMax, 0) }] });
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '–');
  desk.add({ id: 'drives', kind: 'panel', title: 'Drives', sizes: ['s', 'm'], widths: { s: 250, m: 286 },
    end: [mini, el('span', { class: 'keys', 'data-min': 'm' }, key('--amber', 'load'), omega)],
    body: [el('div', { class: 'meters' }, ...meters.map((m) => m.root)), load.box] });
  function configure(h) {
    ({ rpmMax, torqueShare } = h);
    omega.lastChild.textContent = `ω of ${rpmMax}`;
    for (const m of meters) m.limit(torqueShare);
  }
  configure({ rpmMax, torqueShare });
  return {
    configure,
    // load: per leg, of the ceiling (null: unknown)
    update(loads) {
      LEGS.forEach((i) => {
        if (loads) meters[i].set(loads[i], `${num(100 * loads[i], 0)} %`, loads[i] > torqueShare);
        else meters[i].set(0, '–', false);
      });
      if (!loads) { put(mini, '–'); mini.style.color = ''; return; }
      const peak = Math.max(...loads), who = loads.indexOf(peak);
      put(mini, `${num(100 * peak, 0)} % L${who}`);
      mini.style.color = peak > torqueShare ? 'var(--red)' : '';
    },
  };
}

export function trackingPanel(desk, feed) {
  const chart = chartBox(76);
  timeChart(chart.canvas, feed, { unit: 'mm', range: { floor: 0.05 }, ticks: (lo, hi) => [0, hi], series: [
    { get: (b) => b.dist, color: '--amber', label: (b) => num(b.dist, 2) },
    { get: (b) => b.lag, color: '--sky', label: (b) => num(b.lag, 3) }] });
  const to = el('b', { class: 'big', style: 'color: var(--amber)' }, '–'), lag = el('b', { class: 'big', style: 'color: var(--sky)' }, '–');
  const toDeg = el('span', { class: 'deg' }, ''), lagDeg = el('span', { class: 'deg' }, '');
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '–');
  const legRows = el('div', { class: 'meters' }), bars = legBars(legRows);
  desk.add({ id: 'tracking', kind: 'panel', title: 'Tracking', sizes: ['s', 'm'], widths: { s: 200, m: 286 },
    end: [mini, el('span', { class: 'keys', 'data-min': 'm' }, key('--amber', 'to target'), key('--sky', 'lag'))],
    body: [el('div', { class: 'pair', 'data-only': 's' }, el('div', {}, el('span', {}, 'to target mm'), to, toDeg),
      el('div', {}, el('span', {}, 'lag mm'), lag, lagDeg)), chart.box,
    el('div', { 'data-min': 'm' }, el('span', { class: 'muted' }, 'crank lag ° (incl. drive delay)'), legRows)] });
  return {
    // mm and deg: to the target, behind the command; legs: each crank's lag (legbars.js legLag), or null
    update(dist, lagMm, distDeg, lagDegs, legs = null) {
      bars.update(legs ? legs.deg : null, LAG_SCALE);
      put(to, num(dist, 2));
      put(lag, num(lagMm, 3));
      put(toDeg, `${num(distDeg, 2)}°`);
      put(lagDeg, `${num(lagDegs, 3)}°`);
      put(mini, `${num(dist, 2)} mm ${num(distDeg, 1)}°`);
    },
  };
}
