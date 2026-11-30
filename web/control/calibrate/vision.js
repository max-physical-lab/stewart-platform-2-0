// The Calibrate window's Vision mode (user 11-30; host/visioncal.py): how far each leg's reading is from where the camera sees the plate.
//   board     whether the camera sees the calibration board now: corners and trust, or why not ("board not detected" in red)
//   Live|Off  the host's (cal.vision.live): Live measures back to back and the timeline draws each leg's true − read (°) and the still's
//             reprojection rms (px, shaded past the trust limit); Off: Measure takes one, its table shows per leg
//   Calibrate when a leg is off by the host's limit (limit_deg, the skip rule's) or more: calrun.vision.apply re-zeroes those legs to where
//             the camera sees them and checks (host/visionzero.py); the bar shows the host's progress (a still's frames, the judge, the
//             re-zero) while it or a Measure runs, the line under it the job's outcome
//   Download  every row this page has seen, as JSON or CSV
// The page computes nothing: the rows are the host's (cal.vision {since}), polled while the window shows this mode.
import { timeChart, makeFeed } from '../chart/timechart.js';
import { liveSwitch } from '../liveswitch.js';
import { num } from '../readout.js';
import { el, put, tag } from '../ui.js';

const LEGS = [0, 1, 2, 3, 4, 5];
const MIN_SPAN = 60; // s: the timeline's width before a minute of rows exists (then it widens to show them all)
const FAST_MS = 250; // the reads while the host is busy (its progress), instead of the window's poll
const GAP = 5; // s: Live measures every ~1 s (FRAMES at 10 Hz and a judge); rows further apart are separate measurements, not one line
const chart = () => { const c = el('canvas'); return { canvas: c, box: el('div', { class: 'chart' }, c) }; };

/** @param {{ send: (m: object) => void }} o */
export function visionCal({ send }) {
  const rows = []; // every row seen, oldest first (the host's)
  let since = null, trustPx = 2, limit = 0.6, fast = 0;
  const feed = makeFeed(MIN_SPAN, Infinity); // every row this page has seen (the host keeps the last hour; its log keeps all)
  const legs = chart(), px = chart();
  timeChart(legs.canvas, feed, { unit: '°', range: { sym: 0.5 }, gap: GAP, dots: true, series: LEGS.map((i) => ({
    get: (s) => s.e?.[i] ?? null, color: `--leg${i}`, label: (s) => `L${i} ${num(s.e?.[i], 2)}` })) });
  timeChart(px.canvas, feed, { unit: 'px', range: { floor: 1 }, gap: GAP, dots: true, get bands() { return [[trustPx, 1e9]]; },
    series: [{ get: (s) => s.px, color: '--panel-ink', label: (s) => `rms ${num(s.px, 2)}` }] });

  const board = el('p', { class: 'cal-board', role: 'status' }, '–');
  const sw = liveSwitch({ titles: { live: 'measure back to back: the timeline', off: 'measure on a press' },
    onChange: (on) => send({ type: 'cal', action: 'vision.live', on }) });
  tag(sw.root, 'cal.vision.live', 'cal-vision-live');
  const measure = tag(el('button', { class: 'btn primary', type: 'button', onclick: () => send({ type: 'cal', action: 'vision.measure' }) },
    'Measure'), 'cal.vision.measure', 'cal-vision-measure');
  const save = (name, type, text) => {
    const a = el('a', { href: URL.createObjectURL(new Blob([text], { type })), download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 0);
  };
  const stamp = () => new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
  const csv = () => ['at,ok,why,' + LEGS.map((i) => `leg${i}_deg`).join(',') + ',rms_deg,rms_px,corners,trusted']
    .concat(rows.map((r) => [new Date(r.at * 1000).toISOString(), r.ok, JSON.stringify(r.why ?? ''), ...LEGS.map((i) => r.e_deg?.[i] ?? ''),
      r.rms_deg ?? '', r.rms_px ?? '', r.corners, r.trusted].join(','))).join('\n');
  const dl = el('span', { class: 'cal-row' },
    el('button', { class: 'btn sm', type: 'button', title: 'every row this page has seen', onclick: () => save(`vision-${stamp()}.json`, 'application/json', JSON.stringify(rows, null, 1)) }, 'JSON'),
    el('button', { class: 'btn sm', type: 'button', title: 'every row this page has seen', onclick: () => save(`vision-${stamp()}.csv`, 'text/csv', csv()) }, 'CSV'));

  const calib = tag(el('button', { class: 'btn primary', type: 'button', hidden: '',
    title: 're-zero the legs the camera sees off to where it sees them, then measure again (nothing moves; off or stopped)',
    onclick: () => send({ type: 'calrun', action: 'vision.apply' }) }, 'Calibrate'), 'calrun.vision.apply', 'cal-vision-apply');
  const bar = el('progress', { max: 1, value: 0 }), stepText = el('span', { class: 'cal-note' }, '');
  const busyRow = el('div', { class: 'cal-row cal-progress', hidden: '' }, bar, stepText);
  const outcome = el('p', { class: 'cal-note', role: 'status', hidden: '' }, '');
  const cells = LEGS.map((i) => ({ e: el('td', {}, '–'), tr: null, i }));
  const table = el('table', { class: 'cal-legtable' }, el('thead', {}, el('tr', {}, el('th', {}, 'leg'), el('th', {}, 'true − read °'))),
    el('tbody', {}, ...cells.map((c) => (c.tr = el('tr', {}, el('td', {}, `leg ${c.i}`), c.e)))));
  const when = el('p', { class: 'cal-note' }, 'no measurement yet');
  const off = el('section', { class: 'cal-vision-off' }, table, when);
  const live = el('section', { class: 'cal-vision-live cal-charts', hidden: '' }, legs.box, px.box);
  const root = el('section', { class: 'cal-vision' }, el('div', { class: 'cal-row' }, sw.root, el('span', { class: 'gap' }), el('b', { class: 'cal-note' }, 'Download'), dl),
    board, el('div', { class: 'cal-row' }, measure, calib), busyRow, outcome, live, off);

  const paintBoard = (r, busy) => {
    if (!r) { put(board, busy ? 'measuring…' : 'board: not measured yet'); board.dataset.tone = ''; return; }
    const t = r.ok ? `board seen · ${r.corners} corners · rms ${num(r.rms_px, 2)} px${r.trusted ? '' : ` · not trusted (> ${trustPx} px)`}`
      : r.why === 'board not detected' ? 'Board not detected: the camera sees no corner of it' : r.why;
    put(board, t + (busy ? ' · measuring…' : ''));
    board.dataset.tone = r.ok && r.trusted ? 'ok' : r.ok ? 'warn' : 'bad';
  };
  const paintLast = (r) => {
    cells.forEach((c) => {
      c.e.textContent = r?.ok ? num(r.e_deg[c.i], 3) : '–';
      c.tr.classList.toggle('hot', !!r?.ok && Math.abs(r.e_deg[c.i]) >= limit); // off by the limit or more: what Calibrate re-zeroes
    });
    when.textContent = r ? `${new Date(r.at * 1000).toLocaleTimeString()} · rms ${r.ok ? `${num(r.rms_deg, 3)}°` : '–'}` : 'no measurement yet';
  };
  const read = () => send({ type: 'cal', action: 'vision', ...(since == null ? {} : { since }) });
  return {
    root,
    /** poll: the rows after the last one seen */
    read,
    /** cal.vision* reply data: {live, busy, last, rows, trust_px} */
    update(d) {
      if (!d) return;
      trustPx = d.trust_px ?? trustPx;
      limit = d.limit_deg ?? limit;
      for (const r of d.rows ?? []) {
        if (since != null && r.at <= since) continue;
        rows.push(r);
        since = r.at;
        if (r.ok) feed.push({ t: r.at, e: r.e_deg, px: r.rms_px }); // (a row with no still says why in the board line, not as a hole)
      }
      if (rows.length) feed.setSpan(Math.max(MIN_SPAN, rows[rows.length - 1].at - rows[0].at));
      sw.show(d.live);
      live.hidden = !d.live;
      off.hidden = !!d.live;
      measure.disabled = calib.disabled = !!d.busy;
      const r = d.last, over = r?.ok && r.trusted ? LEGS.filter((i) => Math.abs(r.e_deg[i]) >= limit) : [];
      calib.hidden = !over.length && d.progress?.job !== 'calibrate';
      if (over.length) put(calib, `Calibrate legs ${over.join(', ')}`);
      const p = d.progress;
      busyRow.hidden = !p;
      if (p) {
        bar.max = Math.max(1, p.n);
        bar.value = p.k;
        put(stepText, `${p.job === 'calibrate' ? 'calibrating' : 'measuring'}${p.step ? ` · ${p.step}` : ''}${p.n > 1 ? ` · ${p.k}/${p.n}` : ''}`);
      }
      const res = d.result;
      outcome.hidden = !res;
      if (res) {
        put(outcome, `${new Date(res.at * 1000).toLocaleTimeString()} · ${res.ok ? 'calibrated' : 'not calibrated'}: ${res.msg}`);
        outcome.dataset.tone = res.ok ? 'ok' : 'bad';
      }
      clearTimeout(fast);
      if (d.busy) fast = setTimeout(read, FAST_MS); // (the progress, at its pace: the window's poll is slower)
      paintBoard(d.last, d.busy);
      paintLast(d.last);
    },
  };
}
