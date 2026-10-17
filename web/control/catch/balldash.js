// The Ball panel of Balance mode (right dock, dark, folds to its title): the
// ball as it is (the simulated world: --sky, actual) against what the host
// believes (its filter: --amber), the tilt the balancer commands against
// its cap, and what the camera last gave the host. Read-only, like the
// Machine panel; shown only in Balance mode.
import { stripChart } from '../chart.js';
import { el, foldable } from '../ui.js';

const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const swatch = (cls, text) => el('span', { class: cls }, `— ${text} `);
const fmt = (v, d) => (Math.abs(v) < 0.5 * 10 ** -d ? 0 : v).toFixed(d);

export function makeBallDash(right) {
  const chart = stripChart({ series: [{ color: '--sky' }, { color: '--amber' }], floor: 5, unit: 'mm' });
  const cells = [0, 1].map(() => [0, 1, 2, 3].map(() => el('td', {}, '–')));
  const table = el('table', { class: 'grid' },
    el('tr', {}, el('th', {}, ''), ...['x', 'y', 'r mm', 'v mm/s'].map((c) => el('th', {}, c))),
    ...[['ball', 'cool'], ['host', 'hot']].map(([label, cls], i) => el('tr', { class: cls }, el('td', {}, label), ...cells[i])));
  const fill = el('div', { class: 'fill' }), val = el('span', { class: 'val' }, '–');
  const tilt = el('div', { class: 'meter' }, el('span', { class: 'muted' }, 'tilt'),
    el('div', { class: 'track' }, fill), val);
  const gap = el('div', { class: 'muted' }, ''), cam = el('div', { class: 'muted' }, '');
  const root = foldable('panel', 'Ball', 'stewart.ballpanel', true,
    el('h3', {}, 'Off center', el('span', {}, swatch('cool', 'ball'), swatch('hot', 'host'))),
    chart.root, table, tilt, gap, cam);
  root.hidden = true;
  const status = right.querySelector('.panel');
  if (status) status.after(root); // under the status, above Machine
  else right.append(root);
  let width = '', tone = '';

  return {
    root,
    show(on) { root.hidden = !on; },
    reset() {
      chart.reset();
      for (const row of cells) for (const c of row) c.textContent = '–';
      fill.style.width = width = '0%';
      val.textContent = '–';
      gap.textContent = cam.textContent = '';
    },
    // t: sim s; ball: {pos [x, y] plate mm, gap mm, speed mm/s} | null (the
    // tracker's); host: the frame's (est {pos, vel} | null, setpoint, cam?);
    // tiltMax: the balancer's cap (deg) | null
    update(t, ball, host, tiltMax) {
      const est = host.est;
      chart.push(t, [ball ? Math.hypot(...ball.pos) : NaN, est ? Math.hypot(...est.pos) : NaN]);
      const rows = [ball && [...ball.pos, Math.hypot(...ball.pos), ball.speed],
        est && [...est.pos, Math.hypot(...est.pos), Math.hypot(...est.vel)]];
      rows.forEach((v, i) => cells[i].forEach((c, k) => put(c, v ? fmt(v[k], k === 3 ? 0 : 1) : '–')));
      const deg = Math.hypot(host.setpoint[3], host.setpoint[4]); // small angles: the plate's tilt
      const w = tiltMax ? `${Math.min(100, (100 * deg) / tiltMax).toFixed(1)}%` : '0%';
      if (w !== width) fill.style.width = width = w;
      const cls = `fill${tiltMax && deg >= tiltMax - 0.05 ? ' alarm' : ''}`;
      if (cls !== tone) fill.className = tone = cls;
      put(val, tiltMax ? `${deg.toFixed(1)}° of ${tiltMax}°` : `${deg.toFixed(1)}°`);
      put(gap, !ball ? 'no ball on the plate'
        : ball.gap > 0.5 ? `in the air: ${ball.gap.toFixed(1)} mm above the plate` : 'on the plate');
      const c = host.cam; // {t, px | null}: a host that reports what its camera gave it
      put(cam, c === undefined ? '' : !c ? 'camera: no frame yet'
        : c.px ? `camera: seen at (${c.px[0].toFixed(0)}, ${c.px[1].toFixed(0)}) px, `
          + `${(1e3 * (host.t - c.t)).toFixed(0)} ms ago` : 'camera: not seen (hidden or not yet in view)');
    },
  };
}
