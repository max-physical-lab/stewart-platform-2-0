// The Balance dashboard embedded inside Pose control -> Balance (#1225): live 2D top-down plate view,
// actual (SIM: --sky) and camera-tracked host estimate (--amber) readouts, r(t) time chart, tilt meter,
// and status. Works on both SIM and REAL (on REAL the unused sim truth row is hidden).
import { setVar } from 'hwc/control/style.js';
import { timeChart } from 'hwc/control/chart/timechart.js';
import { num } from 'hwc/ui/format.js';
import { token } from 'hwc/shared/tokens.js';
import { el, put } from 'hwc/control/ui.js';
import { stateWord } from 'hwc/control/notice/index.js';

const key = (color, text) => setVar(el('span', { class: 'key' }, el('i'), text), '--key-ink', `var(${color})`);
const MAP_PX = 148;
const TARGET_RING_MM = 20;

function paintMap(ctx, plateRadius, target, ball, est) {
  const s = MAP_PX;
  const cx = s / 2;
  const cy = s / 2;
  const rPx = s * 0.44;
  const k = rPx / Math.max(plateRadius, 1);
  const grid = token('--panel-grid');
  const muted = token('--panel-muted');
  const sky = token('--sky');
  const amber = token('--amber');
  const ink = token('--ink');
  ctx.clearRect(0, 0, s, s);

  // Plate disk and crosshairs
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, rPx, 0, Math.PI * 2);
  ctx.globalAlpha = 0.2;
  ctx.fillStyle = grid;
  ctx.fill();
  ctx.globalAlpha = 0.65;
  ctx.strokeStyle = muted;
  ctx.lineWidth = 1.25;
  ctx.stroke();

  ctx.globalAlpha = 0.4;
  ctx.strokeStyle = muted;
  ctx.setLineDash([3, 3]);
  ctx.beginPath();
  ctx.moveTo(cx - rPx, cy);
  ctx.lineTo(cx + rPx, cy);
  ctx.moveTo(cx, cy - rPx);
  ctx.lineTo(cx, cy + rPx);
  ctx.stroke();
  ctx.restore();

  // Target crosshair and 20 mm settle ring (+x right, +y up)
  const tx = cx + (target?.[0] ?? 0) * k;
  const ty = cy - (target?.[1] ?? 0) * k;
  ctx.save();
  ctx.beginPath();
  ctx.arc(tx, ty, TARGET_RING_MM * k, 0, Math.PI * 2);
  ctx.globalAlpha = 0.4;
  ctx.strokeStyle = sky;
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.globalAlpha = 1;
  ctx.beginPath();
  ctx.moveTo(tx - 5, ty);
  ctx.lineTo(tx + 5, ty);
  ctx.moveTo(tx, ty - 5);
  ctx.lineTo(tx, ty + 5);
  ctx.strokeStyle = sky;
  ctx.lineWidth = 1.25;
  ctx.stroke();
  ctx.restore();

  // SIM ground-truth ball (sky blue)
  if (ball?.pos) {
    const bx = cx + ball.pos[0] * k;
    const by = cy - ball.pos[1] * k;
    ctx.beginPath();
    ctx.arc(bx, by, 5, 0, Math.PI * 2);
    ctx.fillStyle = sky;
    ctx.fill();
  }

  // Host camera-tracked estimate (amber dot + velocity vector)
  if (est?.ok && est.pos) {
    const ex = cx + est.pos[0] * k;
    const ey = cy - est.pos[1] * k;
    if (est.vel) {
      ctx.beginPath();
      ctx.moveTo(ex, ey);
      ctx.lineTo(ex + est.vel[0] * 0.12 * k, ey - est.vel[1] * 0.12 * k);
      ctx.strokeStyle = amber;
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
    ctx.beginPath();
    ctx.arc(ex, ey, 5.5, 0, Math.PI * 2);
    ctx.fillStyle = amber;
    ctx.fill();
    ctx.strokeStyle = ink;
    ctx.lineWidth = 1.25;
    ctx.stroke();
  }
}

function ballRows(ball, est) {
  return [
    ball ? [...ball.pos, Math.hypot(...ball.pos), ball.speed] : null,
    est ? [...est.pos, Math.hypot(...est.pos), est.vel ? Math.hypot(...est.vel) : 0] : null,
  ];
}

function ballGapText(hasSim, ball, est, target) {
  if (hasSim) {
    if (!ball)
      return 'no ball on the plate';
    if (ball.air == null)
      return `${num(ball.gap, 1)} mm above the plate`;
    return ball.air ? `in the air: ${num(ball.gap, 1)} mm up` : 'on the plate';
  }
  if (!est)
    return 'waiting for ball in camera view';
  const distMm = Math.hypot(est.pos[0] - target[0], est.pos[1] - target[1]);
  return `tracking · ${num(distMm, 1)} mm from target`;
}

function tiltState(host, tiltMax) {
  const deg = host?.setpoint ? Math.hypot(host.setpoint[3], host.setpoint[4]) : 0;
  const pct = tiltMax ? `${num(Math.min(100, (100 * deg) / tiltMax), 1)}%` : '0%';
  const cls = `fill${tiltMax && deg >= tiltMax - 0.05 ? ' alarm' : ''}`;
  const label = tiltMax ? `${num(deg, 1)}° / ${num(tiltMax, 1)}°` : `${num(deg, 1)}°`;
  return { pct, cls, label };
}

export function makeBallDash(feed, plateRadius = 140) {
  const mapCanvas = el('canvas', { class: 'ball-map', width: String(MAP_PX), height: String(MAP_PX) });
  const mapCtx = mapCanvas.getContext('2d');
  const canvas = el('canvas');
  timeChart(canvas, feed, { unit: 'mm', range: { floor: 5 }, ticks: (lo, hi) => [0, hi], series: [
    { get: (b) => b.ballR, color: '--sky', label: (b) => num(b.ballR, 1) },
    { get: (b) => b.estR, color: '--amber', label: (b) => num(b.estR, 1) }] });
  const cells = [0, 1].map(() => [0, 1, 2, 3].map(() => el('td', {}, '–')));
  const simRow = el('tr', { class: 'cool' }, el('td', {}, 'ball'), ...cells[0]);
  const estRow = el('tr', { class: 'hot' }, el('td', {}, 'host'), ...cells[1]);
  const table = setVar(el('table', { class: 'grid' },
    el('tr', {}, el('th', {}, ''), ...['x', 'y', 'r mm', 'v mm/s'].map((c) => el('th', {}, c))),
    simRow, estRow), '--label', '5ch');
  const fill = el('div', { class: 'fill' }), val = el('span', { class: 'val' }, '–');
  const tilt = el('div', { class: 'meter tilt' }, el('span', { class: 'muted' }, 'tilt'), el('div', { class: 'track' }, fill), val);
  const gap = el('div', { class: 'muted line' }, '');
  const simKey = key('--sky', 'ball');
  const keys = el('div', { class: 'keys ball-keys' }, simKey, key('--amber', 'host'));
  const chartBox = setVar(el('div', { class: 'chart' }, canvas), '--chart-h', '72px');
  const root = el('div', { class: 'ball-dash', hidden: '' },
    el('div', { class: 'ball-map-wrap' }, mapCanvas),
    keys, chartBox, table, tilt, gap);
  let width = '', tone = '';
  if (mapCtx)
    paintMap(mapCtx, plateRadius, [0, 0], null, null);

  return {
    root,
    show: (on) => {
      root.hidden = !on;
    },
    reset() {
      for (const row of cells)
        for (const c of row)
          c.textContent = '–';
      setVar(fill, '--bar-w', '0%');
      width = '0%';
      val.textContent = '–';
      stateWord(gap, '');
      if (mapCtx)
        paintMap(mapCtx, plateRadius, [0, 0], null, null);
    },
    // ball: {pos [x, y] plate mm, gap mm, speed mm/s, air} | null;
    // host: {est {ok, pos, vel, target} | null, setpoint}; tiltMax: deg | null
    update(ball, host, tiltMax, { hasSim = true } = {}) {
      const est = host?.est?.ok && host.est.pos ? host.est : null;
      simRow.hidden = !hasSim;
      simKey.hidden = !hasSim;
      const rows = ballRows(ball, est);
      rows.forEach((v, i) => cells[i].forEach((c, k) => put(c, num(v ? v[k] : null, k === 3 ? 0 : 1))));
      const t = tiltState(host, tiltMax);
      if (t.pct !== width) {
        setVar(fill, '--bar-w', t.pct);
        width = t.pct;
      }
      if (t.cls !== tone)
        fill.className = tone = t.cls;
      put(val, t.label);
      const target = host?.est?.target ?? [0, 0];
      if (mapCtx)
        paintMap(mapCtx, plateRadius, target, ball, est);
      stateWord(gap, ballGapText(hasSim, ball, est, target));
    },
  };
}
