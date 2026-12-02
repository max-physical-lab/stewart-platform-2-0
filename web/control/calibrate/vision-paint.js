// The Vision mode's readouts (Phase 9: split from vision.js): each paints one part of the Vision card from the host's data (a row, the
// board, τ, the Follow state). Every painter writes its own node through the feedback forms (notice/: a state word, a note) and reads no
// state of its own: the limits (trust, the leg limit) and the lines are the caller's, passed in.
import { num } from 'hwc/ui/format.js';
import { stateWord } from '../notice/index.js';

// the board line: whether the camera sees the calibration board, its corners and trust, or why not
export function paintBoard(board, r, busy, trustPx) {
  if (!r) { stateWord(board, busy ? 'measuring…' : 'board: not measured yet'); board.dataset.tone = ''; return; }
  const t = r.ok ? `board seen · ${r.corners} corners · rms ${num(r.rms_px, 2)} px${r.trusted ? '' : ` · not trusted (> ${trustPx} px)`}`
    : r.why === 'board not detected' ? 'Board not detected: the camera sees no corner of it' : r.why;
  stateWord(board, t + (busy ? ' · measuring…' : ''));
  board.dataset.tone = r.ok && r.trusted ? 'ok' : r.ok ? 'warn' : 'bad';
}

// the Off table: each leg's true − read, the row marked hot where the leg is off by the limit or more (what Calibrate re-zeroes), and the
// time and the still's rms
export function paintLast(cells, when, r, limit) {
  cells.forEach((c) => {
    c.e.textContent = r?.ok ? num(r.e_deg[c.i], 3) : '–';
    c.tr.classList.toggle('hot', !!r?.ok && Math.abs(r.e_deg[c.i]) >= limit);
  });
  stateWord(when, r ? `${new Date(r.at * 1000).toLocaleTimeString()} · rms ${r.ok ? `${num(r.rms_deg, 3)}°` : '–'}` : 'no measurement yet');
}

// τ: its value ± σ and the rows it came from (or why it is not measured or not stored)
export function paintTau(tauLine, t) {
  if (!t) return;
  const ms = (s) => num(s * 1e3, 1);
  const lag = t.lag;
  let text = t.sd_s == null ? 'τ not measured: Live rows are trusted only near rest' : `τ ${ms(t.s)} ± ${ms(t.sd_s)} ms`;
  if (lag?.ok) text += ` · from ${lag.n} rows`;
  else if (lag) text += ` · last try: ${lag.why}`;
  if (t.store_error) text += ` · not stored: ${t.store_error}`;
  stateWord(tauLine, text);
  tauLine.dataset.tone = t.store_error || (lag && !lag.ok) ? 'warn' : t.sd_s == null ? '' : 'ok';
}

// the Live row's line: its corners, speed, σ, and whether it is trusted (and why not: the rms or the σ over the limit)
export function paintRow(rowNote, r, trustPx) {
  if (!r) { rowNote.clear(); return; }
  if (!r.ok) { rowNote.set(`last row: ${r.why}`, 'warn'); return; }
  const why = r.rms_px > trustPx ? `rms ${num(r.rms_px, 2)} px > ${trustPx}` : `σ ${num(r.sigma_deg, 3)}° > the limit (too fast for ${r.tau_known ? 'τ' : 'an unmeasured τ'})`;
  rowNote.set(`last row · ${r.corners} corners · ${num(r.speed_deg_s, 1)} °/s · σ ${num(r.sigma_deg, 3)}° · ${r.trusted ? 'trusted' : `not trusted: ${why}`}`, r.trusted ? 'ok' : 'warn');
}

// the Follow line: on or off, the corrections and the trusted rows they came from, and the last one. Hidden while off with no events.
// Returns whether Follow is on (the host's), for the toggle.
export function paintFollow(follow, followLine, f) {
  const following = !!f?.on;
  follow.set(following);
  followLine.hidden = !f || (!following && !f.events?.length);
  if (followLine.hidden) return following;
  const sgn = (v) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${num(Math.abs(v), 2)}°`;
  const ev = f.events?.[f.events.length - 1];
  const last = !ev ? 'no leg off yet' : `${new Date(ev.at * 1000).toLocaleTimeString()} · ${ev.legs.map((l, k) => `L${l} ${sgn(ev.deg[k])}`).join(' ')}`;
  stateWord(followLine, `Follow ${following ? 'on' : 'off'} · ${f.counts.applied} corrections from ${f.counts.used} trusted rows · last: ${last}`);
  followLine.dataset.tone = following ? 'ok' : '';
  return following;
}

