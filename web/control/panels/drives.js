// Drives and Tracking (dark panels, read-only; amber = target / command,
// sky = actual). Each is a window table entry (plan.js) and reads the feed's samples.
// Drives: each leg's motor load, the peak |torque| as a share of the drive's
// ceiling at the speed it ran (frame sim.load, since the last frame: only a
// simulator has it, a real drive shows –), with a tick at the share the
// planner may use (hello.torqueShare); larger, its chart against the fastest
// motor's speed as a share of the cap (hello.rpmMax). Collapsed: the peak
// and its leg, red past the planner's share.
// Tracking: how far the machine is from its target (to target) and behind
// its command (lag): mm, and the largest angle off (deg); small, the numbers;
// larger, the mm over time (one unit per chart: the angles stay in numbers)
// and each leg's crank lag (web/control/chart/legbars.js).
import { LEGS } from '../common.js';
import { legBars } from '../chart/legbars.js';
import { plot } from 'hwc/control/chart/plot.js';
import { UNKNOWN, el, key, large, meter, num, put } from 'hwc/control/ui.js';

const LAG_SCALE = 5; // deg: a crank lag bar's full width (clipped past it; the number says)
const mini = () => el('span', { class: 'mini', 'data-c': 'only' }, '–');

// feed: samples {load: share of the ceiling per leg | null, loadMax %, wMax %}; configure: every hello's {rpmMax, torqueShare}
export function drivesPanel(body, { data: feed, title, rpmMax, torqueShare }) {
  // the kit meter: the share is its tick (shown from the start, moved by configure); the dash until the first frame (the kit
  // writes no text at build)
  const meters = LEGS.map((i) => {
    const m = meter({ label: `τ L${i}`, tick: torqueShare });
    m.set(NaN, UNKNOWN);
    return m;
  });
  const omega = key('--sky', '');
  const load = plot({ unit: '%', range: [0, 100], ticks: [0, 100], series: [
    { get: (b) => b.loadMax, color: '--amber', label: (b) => num(b.loadMax, 0) },
    { get: (b) => b.wMax, color: '--sky', label: (b) => num(b.wMax, 0) }] }, { feed, height: 64 });
  const peakText = mini();
  title.append(peakText, el('span', { class: 'keys', 'data-min': 'm' }, key('--amber', 'load'), omega));
  body.append(el('div', { class: 'meters drives-meters' }, ...meters.map((m) => m.root)), large(load.root));
  function configure(h) {
    ({ rpmMax, torqueShare } = h);
    omega.lastChild.textContent = `ω of ${rpmMax}`;
    for (const m of meters)
      m.setTick(torqueShare);
  }
  configure({ rpmMax, torqueShare });
  feed.subscribe(({ load: loads }) => {
    // an unknown load: an empty fill and the dash (the kit takes NaN as unknown: no valuenow, a 0% fill); the tone is a string
    LEGS.forEach((i) => {
      const f = loads ? loads[i] : NaN, known = Number.isFinite(f);
      meters[i].set(known ? f : NaN, known ? `${num(100 * f, 0)} %` : UNKNOWN, loads && f > torqueShare ? 'bad' : '');
    });
    if (!loads) {
      put(peakText, '–');
      peakText.classList.remove('over');
      return;
    }
    const peak = Math.max(...loads), who = loads.indexOf(peak);
    put(peakText, `${num(100 * peak, 0)} % L${who}`);
    peakText.classList.toggle('over', peak > torqueShare);
  });
  return { configure };
}

// feed: samples {dist mm, lag mm, distDeg, lagDeg, legs: legbars.js legLag | null}: to the target, behind the command
export function trackingPanel(body, { data: feed, title }) {
  const chart = plot({ unit: 'mm', range: { floor: 0.05 }, ticks: (lo, hi) => [0, hi], series: [
    { get: (b) => b.dist, color: '--amber', label: (b) => num(b.dist, 2) },
    { get: (b) => b.lag, color: '--sky', label: (b) => num(b.lag, 3) }] }, { feed, height: 76 });
  const to = el('b', { class: 'big amber' }, '–'), lag = el('b', { class: 'big sky' }, '–');
  const toDeg = el('span', { class: 'deg' }, ''), lagDeg = el('span', { class: 'deg' }, '');
  const short = mini();
  const legRows = el('div', { class: 'meters' }), bars = legBars(legRows);
  title.append(short, el('span', { class: 'keys', 'data-min': 'm' }, key('--amber', 'to target'), key('--sky', 'lag')));
  body.append(el('div', { class: 'pair', 'data-only': 's' }, el('div', {}, el('span', {}, 'to target mm'), to, toDeg),
    el('div', {}, el('span', {}, 'lag mm'), lag, lagDeg)), large(chart.root),
  large(el('span', { class: 'muted' }, 'crank lag ° (incl. drive delay)'), legRows));
  feed.subscribe((s) => {
    bars.update(s.legs ? s.legs.deg : null, LAG_SCALE);
    put(to, num(s.dist, 2));
    put(lag, num(s.lag, 3));
    put(toDeg, `${num(s.distDeg, 2)}°`);
    put(lagDeg, `${num(s.lagDeg, 3)}°`);
    put(short, `${num(s.dist, 2)} mm ${num(s.distDeg, 1)}°`);
  });
}
