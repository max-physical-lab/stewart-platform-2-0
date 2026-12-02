// The Calibrate window's Vision mode (user 11-30; host/camera/visioncal.py): how far each leg's reading is from where the camera sees the plate.
//   board     whether the camera sees the calibration board now: corners and trust, or why not ("board not detected" in red)
//   Live|Off  the host's (cal.vision.live): Live measures back to back and the timeline draws each leg's true − read (°) and the still's
//             reprojection rms (px, shaded past the trust limit); Off: Measure takes one, its table shows per leg
//   Calibrate when a leg is off by the host's limit (limit_deg, the skip rule's) or more: calrun.vision.apply re-zeroes those legs to where
//             the camera sees them and checks (host/camera/visionzero.py); the bar shows the host's progress (a still's frames, the judge, the
//             re-zero) while it or a Measure runs, the line under it the job's outcome
//   τ         the camera's time offset (cal.vision tau: the store's, kept across hub restarts): its value ± σ and the rows it came from,
//             or that it is not measured (Live rows then trusted only near rest); Measure τ (Live, cal.vision.tau) estimates it from
//             the motion Live saw; under the timeline the last row's speed, σ and why it is or is not trusted
//   Follow    the host's (calrun.vision.follow, host/camera/visiontrim.py): Live on and its trusted rows trim each leg the camera sees off, as
//             increments in any state (a move, Stream, Balance, Auto); the line under it says its last increments
//   Download  every row this page has seen, as JSON or CSV
// The page computes nothing: the rows are the host's (cal.vision {since}), polled while the window shows this mode.
import { policy } from '../policy.js';
import { bindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { LEGS } from '../common.js';
import { timeChart, makeFeed } from '../chart/timechart.js';
import { liveSwitch } from '../liveswitch.js';
import { num } from 'hwc/ui/format.js';
import { button, el, lockNode, put, tag, toggle } from '../ui.js';
import { inlineNote, progress, stateWord } from '../notice/index.js';
import { cmd, quietBeforeHello } from '../proto/cmd.js';
import { haveRows } from '../verbmsg.js';

const MIN_SPAN = 60; // s: the timeline's width before a minute of rows exists (then it widens to show them all)
 // the reads while the host is busy (its progress), instead of the window's poll
 // s: Live measures every ~1 s (FRAMES at 10 Hz and a judge); rows further apart are separate measurements, not one line
const chart = () => { const c = el('canvas'); return { canvas: c, box: el('div', { class: 'chart' }, c) }; };

/** @param {{ send: (m: object) => void, onRefuse?: (r: { message: string }) => void, gate?: import('../gate/gate.js').Gate }} o (onRefuse: a poll the host's rows refuse; gate: the page's) */
export function visionCal({ send, onRefuse, gate = openGate() }) {
  const rows = []; // every row seen, oldest first (the host's)
  let since = null, trustPx = 2, limit = 0.6, fast = 0;
  const feed = makeFeed(MIN_SPAN, Infinity); // every row this page has seen (the host keeps the last hour; its log keeps all)
  const legs = chart(), px = chart();
  timeChart(legs.canvas, feed, { unit: '°', range: { sym: 0.5 }, gap: policy.calibrate.liveGapS, dots: true, series: LEGS.map((i) => ({
    get: (s) => s.e?.[i] ?? null, color: `--leg${i}`, label: (s) => `L${i} ${num(s.e?.[i], 2)}` })) });
  timeChart(px.canvas, feed, { unit: 'px', range: { floor: 1 }, gap: policy.calibrate.liveGapS, dots: true, get bands() { return [[trustPx, 1e9]]; },
    series: [{ get: (s) => s.px, color: '--panel-ink', label: (s) => `rms ${num(s.px, 2)}` }] });

  const board = el('p', { class: 'cal-board' }, '–'); // a state word (notice/ form 3): its words are read where the operator looks, no role
  // a refused press is said on this card's own line; each press clears its own refusal only. The poll's refusal (onRefuse: the panel's
  // reads, say) stays on the line until a reply to it: a press does not blank it
  const said = inlineNote();
  let pressMsg = '', pollMsg = '';
  const showSaid = () => { const m = pressMsg || pollMsg; said.set(m, m ? 'bad' : undefined); };
  const pressRefuse = (r) => { pressMsg = r.message; showSaid(); };
  const pressClear = () => { pressMsg = ''; showSaid(); };
  const sw = liveSwitch({ titles: { live: 'measure back to back: the timeline', off: 'measure on a press' },
    onChange: (on) => { pressClear(); cmd.run(send, 'cal', 'vision.live', { on }, pressRefuse); } });
  tag(sw.root, 'cal.vision.live', 'cal-vision-live');
  for (const b of sw.root.querySelectorAll('button')) bindLock(b, gate, 'cal.vision.live'); // each of Live | Off waits for the pause and the lease
  let following = false; // the host's: the button shows it on each reply (paintFollow); a press only asks for the change
  const follow = toggle({ label: 'Follow', size: 'sm', attrs: { class: 'cal-follow' },
    title: 'Live, and each leg the camera sees off trimmed back as it moves (increments, in any state)',
    onChange: (on) => { follow.set(following); pressClear(); cmd.run(send, 'calrun', 'vision.follow', { on }, pressRefuse); } });
  bindLock(tag(follow.root, 'calrun.vision.follow', 'cal-vision-follow'), gate, 'calrun.vision.follow');
  const followLine = el('p', { class: 'cal-note', hidden: '' }, ''); // the Follow line: a state word (form 3)
  const measure = bindLock(tag(button('Measure', () => { pressClear(); cmd.run(send, 'cal', 'vision.measure', {}, pressRefuse); }, { variant: 'primary' }), 'cal.vision.measure', 'cal-vision-measure'), gate, 'cal.vision.measure');
  const save = (name, type, text) => {
    const a = el('a', { href: URL.createObjectURL(new Blob([text], { type })), download: name });
    a.click();
    policy.after(() => URL.revokeObjectURL(a.href), policy.calibrate.revoke);
  };
  const stamp = () => new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
  const csv = () => ['at,ok,why,' + LEGS.map((i) => `leg${i}_deg`).join(',') + ',rms_deg,rms_px,corners,trusted']
    .concat(rows.map((r) => [new Date(r.at * 1000).toISOString(), r.ok, JSON.stringify(r.why ?? ''), ...LEGS.map((i) => r.e_deg?.[i] ?? ''),
      r.rms_deg ?? '', r.rms_px ?? '', r.corners, r.trusted].join(','))).join('\n');
  const dl = el('span', { class: 'cal-row' },
    button('JSON', () => save(`vision-${stamp()}.json`, 'application/json', JSON.stringify(rows, null, 1)), { size: 'sm', title: 'every row this page has seen' }),
    button('CSV', () => save(`vision-${stamp()}.csv`, 'text/csv', csv()), { size: 'sm', title: 'every row this page has seen' }));

  const calib = bindLock(tag(button('Calibrate', () => { pressClear(); cmd.run(send, 'calrun', 'vision.apply', {}, pressRefuse); }, { variant: 'primary', attrs: { hidden: '' },
    title: 're-zero the legs the camera sees off to where it sees them, then measure again (nothing moves; off or stopped)' }), 'calrun.vision.apply', 'cal-vision-apply'), gate, 'calrun.vision.apply');
  const tauLine = el('p', { class: 'cal-note' }, 'τ –'); // a state word (form 3)
  const tauBtn = bindLock(tag(button('Measure τ', () => { pressClear(); cmd.run(send, 'cal', 'vision.tau', {}, pressRefuse); }, { size: 'sm',
    title: "the camera's time offset from the motion Live saw: move the cranks (an accelerating motion) while Live is on, then press" }), 'cal.vision.tau', 'cal-vision-tau'), gate, 'cal.vision.tau');
  const rowNote = inlineNote(1); // the last row's line (form 1): a result, not announced; a refusal of the stream is the one alert it says
  rowNote.root.classList.add('cal-note');
  const busy = progress();
  const outcome = inlineNote(1); // the job's outcome (form 1): a result, not announced
  outcome.root.classList.add('cal-note');
  outcome.root.hidden = true;
  const cells = LEGS.map((i) => ({ e: el('td', {}, '–'), tr: null, i }));
  const table = el('table', { class: 'cal-legtable' }, el('thead', {}, el('tr', {}, el('th', {}, 'leg'), el('th', {}, 'true − read °'))),
    el('tbody', {}, ...cells.map((c) => (c.tr = el('tr', {}, el('td', {}, `leg ${c.i}`), c.e)))));
  const when = el('p', { class: 'cal-note' }, 'no measurement yet');
  const off = el('section', { class: 'cal-vision-off' }, table, when);
  const live = el('section', { class: 'cal-vision-live cal-charts', hidden: '' }, legs.box, px.box);
  const root = el('section', { class: 'cal-vision' }, el('div', { class: 'cal-row' }, sw.root, follow.root, el('span', { class: 'gap' }), el('b', { class: 'cal-note' }, 'Download'), dl),
    board, followLine, tauLine, el('div', { class: 'cal-row' }, measure, tauBtn, calib), busy.root, outcome.root, live, rowNote.root, said.root, off);

  const paintBoard = (r, busy) => {
    if (!r) { stateWord(board, busy ? 'measuring…' : 'board: not measured yet'); board.dataset.tone = ''; return; }
    const t = r.ok ? `board seen · ${r.corners} corners · rms ${num(r.rms_px, 2)} px${r.trusted ? '' : ` · not trusted (> ${trustPx} px)`}`
      : r.why === 'board not detected' ? 'Board not detected: the camera sees no corner of it' : r.why;
    stateWord(board, t + (busy ? ' · measuring…' : ''));
    board.dataset.tone = r.ok && r.trusted ? 'ok' : r.ok ? 'warn' : 'bad';
  };
  const paintLast = (r) => {
    cells.forEach((c) => {
      c.e.textContent = r?.ok ? num(r.e_deg[c.i], 3) : '–';
      c.tr.classList.toggle('hot', !!r?.ok && Math.abs(r.e_deg[c.i]) >= limit); // off by the limit or more: what Calibrate re-zeroes
    });
    stateWord(when, r ? `${new Date(r.at * 1000).toLocaleTimeString()} · rms ${r.ok ? `${num(r.rms_deg, 3)}°` : '–'}` : 'no measurement yet');
  };
  const ms = (s) => num(s * 1e3, 1);
  const paintTau = (t) => {
    if (!t) return;
    const lag = t.lag;
    let text = t.sd_s == null ? 'τ not measured: Live rows are trusted only near rest' : `τ ${ms(t.s)} ± ${ms(t.sd_s)} ms`;
    if (lag?.ok) text += ` · from ${lag.n} rows`;
    else if (lag) text += ` · last try: ${lag.why}`;
    if (t.store_error) text += ` · not stored: ${t.store_error}`;
    stateWord(tauLine, text);
    tauLine.dataset.tone = t.store_error || (lag && !lag.ok) ? 'warn' : t.sd_s == null ? '' : 'ok';
  };
  const paintRow = (r) => {
    if (!r) { rowNote.clear(); return; }
    if (!r.ok) { rowNote.set(`last row: ${r.why}`, 'warn'); return; }
    const why = r.rms_px > trustPx ? `rms ${num(r.rms_px, 2)} px > ${trustPx}` : `σ ${num(r.sigma_deg, 3)}° > the limit (too fast for ${r.tau_known ? 'τ' : 'an unmeasured τ'})`;
    rowNote.set(`last row · ${r.corners} corners · ${num(r.speed_deg_s, 1)} °/s · σ ${num(r.sigma_deg, 3)}° · ${r.trusted ? 'trusted' : `not trusted: ${why}`}`, r.trusted ? 'ok' : 'warn');
  };
  const sgn = (v) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${num(Math.abs(v), 2)}°`;
  const paintFollow = (f) => {
    following = !!f?.on;
    follow.set(following);
    followLine.hidden = !f || (!following && !f.events?.length);
    if (followLine.hidden) return;
    const ev = f.events?.[f.events.length - 1];
    const last = !ev ? 'no leg off yet' : `${new Date(ev.at * 1000).toLocaleTimeString()} · ${ev.legs.map((l, k) => `L${l} ${sgn(ev.deg[k])}`).join(' ')}`;
    stateWord(followLine, `Follow ${following ? 'on' : 'off'} · ${f.counts.applied} corrections from ${f.counts.used} trusted rows · last: ${last}`);
    followLine.dataset.tone = following ? 'ok' : '';
  };
  const read = () => { if (!gate.why('cal.vision')) cmd.run(send, 'cal', 'vision', since == null ? {} : { since }, haveRows() ? onRefuse : quietBeforeHello); }; // (a read the gate holds is not sent: the last reply stands) // (no row before the hello: quiet; after it, the window's own line)
  return {
    root,
    /** a poll the host refuses: this card's own line (shown in Vision mode); '' clears it */
    say: (msg) => { pollMsg = msg; showSaid(); },
    /** poll: the rows after the last one seen */
    read,
    /** cal.vision* reply data: {live, busy, last, rows, trust_px, limit_deg, progress, result, tau, follow} */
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
      live.hidden = rowNote.root.hidden = tauBtn.hidden = !d.live;
      off.hidden = !!d.live;
      // a measurement the host is running: Measure and Calibrate wait for it (the host has no words of its own for it)
      const busyWhy = d.busy ? 'a measurement is running' : null;
      lockNode(measure, busyWhy);
      lockNode(calib, busyWhy);
      const r = d.last, over = r?.ok && r.trusted ? LEGS.filter((i) => Math.abs(r.e_deg[i]) >= limit) : [];
      calib.hidden = !over.length && d.progress?.job !== 'calibrate';
      if (over.length) put(calib, `Calibrate legs ${over.join(', ')}`);
      const p = d.progress;
      // the bar's value is clamped into [0, n] here (progressRow throws beyond it); no bar without a positive finite n (a job's
      // count the host has not given), and a value that is not finite runs the bar with no measure
      const n = p?.n;
      busy.show(p && Number.isFinite(n) && n > 0 ? { value: Number.isFinite(p.k) ? Math.min(n, Math.max(0, p.k)) : null, max: n,
        text: `${p.job === 'calibrate' ? 'calibrating' : 'measuring'}${p.step ? ` · ${p.step}` : ''}${n > 1 ? ` · ${p.k}/${n}` : ''}` } : null);
      const res = d.result;
      outcome.root.hidden = !res;
      if (res) {
        outcome.set(`${new Date(res.at * 1000).toLocaleTimeString()} · ${res.ok ? 'calibrated' : 'not calibrated'}: ${res.msg}`, res.ok ? 'ok' : 'warn');
      }
      policy.clear(fast);
      if (d.busy) fast = policy.after(read, policy.calibrate.fast); // (the progress, at its pace: the window's poll is slower)
      paintBoard(d.last, d.busy);
      paintLast(d.last);
      paintTau(d.tau);
      paintFollow(d.follow);
      if (d.live) paintRow(d.last);
      if (d.live && d.stream?.error) rowNote.set(`the stream: ${d.stream.error}`, 'warn');
    },
  };
}
