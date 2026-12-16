// The Ball window of Balance mode (a dark panel on the desk): the ball as it
// is (the simulated world: --sky, actual) against what the host believes
// (its filter: --amber), the tilt the balancer commands against its cap, and
// whether the ball is on the plate. Read-only; shown only in Balance. Small:
// the tilt and where the ball is; medium: and its distance from the center
// over time (the charts' feed: samples' ballR, estR) and the numbers.
// Collapsed: how far off center the ball is.
import { setVar } from '../style.js';
import { timeChart } from '../chart/timechart.js';
import { num } from 'hwc/ui/format.js';
import { el, put } from '../ui.js';

const key = (color, text) => setVar(el('span', { class: 'key' }, el('i'), text), '--key-ink', `var(${color})`);

export function makeBallDash(desk, feed) {
  const canvas = el('canvas');
  timeChart(canvas, feed, { unit: 'mm', range: { floor: 5 }, ticks: (lo, hi) => [0, hi], series: [
    { get: (b) => b.ballR, color: '--sky', label: (b) => num(b.ballR, 1) },
    { get: (b) => b.estR, color: '--amber', label: (b) => num(b.estR, 1) }] });
  const cells = [0, 1].map(() => [0, 1, 2, 3].map(() => el('td', {}, '–')));
  const table = setVar(el('table', { class: 'grid', 'data-min': 'm' },
    el('tr', {}, el('th', {}, ''), ...['x', 'y', 'r mm', 'v mm/s'].map((c) => el('th', {}, c))),
    ...[['ball', 'cool'], ['host', 'hot']].map(([label, cls], i) => el('tr', { class: cls }, el('td', {}, label), ...cells[i]))), '--label', '5ch');
  const fill = el('div', { class: 'fill' }), val = el('span', { class: 'val' }, '–');
  const tilt = el('div', { class: 'meter tilt' }, el('span', { class: 'muted' }, 'tilt'), el('div', { class: 'track' }, fill), val);
  const gap = el('div', { class: 'muted line' }, '');
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '–');
  const w = desk.add({ id: 'ball', kind: 'panel', title: 'Ball', sizes: ['s', 'm'], widths: { s: 250, m: 286 },
    end: [mini, el('span', { class: 'keys', 'data-min': 'm' }, key('--sky', 'ball'), key('--amber', 'host'))],
    body: [setVar(el('div', { class: 'chart', 'data-min': 'm' }, canvas), '--chart-h', '76px'), table, tilt, gap] });
  w.show(false, 'Balance');
  let width = '', tone = '';

  return {
    show: (on) => w.show(on, 'Balance'), // Balance mode shown or left (web/control/catch/view.js)
    reset() {
      for (const row of cells)
        for (const c of row)
        c.textContent = '–';
      setVar(fill, '--bar-w', '0%');
      width = '0%';
      val.textContent = '–';
      gap.textContent = mini.textContent = '';
    },
    // ball: {pos [x, y] plate mm, gap mm, speed mm/s, air (the gap is past the host's landed_mm; null: no judge)} | null (view.js);
    // host: the frame's (est {pos, vel} | null, setpoint); tiltMax: the balancer's cap (deg) | null
    update(ball, host, tiltMax) {
      const est = host.est;
      const rows = [ball && [...ball.pos, Math.hypot(...ball.pos), ball.speed],
        est && [...est.pos, Math.hypot(...est.pos), Math.hypot(...est.vel)]];
      rows.forEach((v, i) => cells[i].forEach((c, k) => put(c, num(v ? v[k] : null, k === 3 ? 0 : 1))));
      const deg = Math.hypot(host.setpoint[3], host.setpoint[4]); // small angles: the plate's tilt
      const ww = tiltMax ? `${num(Math.min(100, (100 * deg) / tiltMax), 1)}%` : '0%';
      if (ww !== width) {
        setVar(fill, '--bar-w', ww);
        width = ww;
      }
      const cls = `fill${tiltMax && deg >= tiltMax - 0.05 ? ' alarm' : ''}`;
      if (cls !== tone)
        fill.className = tone = cls;
      put(val, tiltMax ? `${num(deg, 1)}° / ${num(tiltMax, 1)}°` : `${num(deg, 1)}°`);
      put(gap, !ball ? 'no ball on the plate'
        : ball.air == null ? `${num(ball.gap, 1)} mm above the plate` // no judge (hello): the gap only
        : ball.air ? `in the air: ${num(ball.gap, 1)} mm up` : 'on the plate');
      put(mini, ball ? `${num(Math.hypot(...ball.pos), 1)} mm off` : 'no ball');
    },
  };
}
