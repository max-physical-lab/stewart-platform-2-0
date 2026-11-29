// The Calibrate card's legs (docs/unify-plan/06 P3.8, 12 §3.5): one row per leg from cal.status (zero, turns, the current), and the
// writes it may make: the current (calrun.current, drives off), zero apply (calrun.zero.apply, manual: the rev the page saw), a trim
// per leg (calrun.trim, crank-level only). Calibration writes live here only (the Legs card owns motion). Each message is built by
// verbMsg from the host's verb row (its bounds and defaults, never copied here); a refusal comes back as the host's words (refusals.js).
import { el, tag } from '../ui.js';
import { rowOf, verbMsg } from '../verbmsg.js';

const LEGS = [0, 1, 2, 3, 4, 5];
const dash = (v) => (v == null ? '–' : typeof v === 'number' ? v.toFixed(2) : String(v));
const at = (a, i) => (Array.isArray(a) ? a[i] : a);

/** @param {{ send: (m: object) => void, rev: () => (number | undefined) }} o */
export function legsCard({ send, rev }) {
  const body = el('tbody', {});
  const say = el('p', { class: 'cal-note' }, '');
  // the rows are the hello's (read when used: this card is built before the hello arrives); a message is built from its row and sent; a
  // value the row's bounds refuse is said here, not sent (the host would refuse it too)
  const out = (type, action, values) => {
    try { send(verbMsg(rowOf(type, action), values)); say.textContent = ''; } catch (e) { say.textContent = String(e.message ?? e); }
  };
  const ma = el('input', { type: 'number', min: 100, max: 3000, step: 50, value: 1000, 'aria-label': 'current, mA', class: 'cal-field' });
  let shown = false; // the bounds and the pre-fill once, when the hello's row is there (a poll after it must not reset what the operator typed)
  const bounds = () => {
    const r = rowOf('calrun', 'current');
    if (!r || shown) return;
    shown = true;
    ma.min = r.bounds.ma[0]; ma.max = r.bounds.ma[1]; ma.value = r.defaults?.ma ?? ma.value;
  };
  const cur = tag(el('button', { class: 'btn', type: 'button', onclick: () => out('calrun', 'current', { ma: Number(ma.value) }) }, 'Set current'),
    'calrun.current', 'cal-current');
  const zero = tag(el('button', { class: 'btn primary', type: 'button', onclick: () => out('calrun', 'zero.apply', { source: 'manual', legs: 'all', expect_rev: rev() }) },
    'Zero (manual)'), 'calrun.zero.apply', 'cal-zero-apply-manual');
  const rows = LEGS.map((i) => {
    const cell = el('td', { 'data-leg': i }, '–'), zeroC = el('td', {}, '–'), turnsC = el('td', {}, '–'), currentC = el('td', {}, '–');
    const up = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => out('calrun', 'trim', { leg: i, deg: 0.1 }) }, '+'),
      'calrun.trim', `cal-trim-${i}+`);
    const down = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => out('calrun', 'trim', { leg: i, deg: -0.1 }) }, '−'),
      'calrun.trim', `cal-trim-${i}-`);
    const tr = el('tr', {}, el('td', {}, `leg ${i}`), cell, zeroC, turnsC, currentC, el('td', {}, up, ' ', down));
    return { i, cell, zeroC, turnsC, currentC, tr };
  });
  rows.forEach((r) => body.append(r.tr));
  const status = tag(el('button', { class: 'btn sm', type: 'button', title: 'read the calibration file now', onclick: () => send({ type: 'cal', action: 'status' }) }, 'Status'), 'cal.status', 'cal-header');
  const root = el('section', { class: 'cal-legs' }, el('div', { class: 'cal-row' }, status, el('label', { class: 'cal-note', title: 'the drives\' run current (calrun.current: drives off)' }, 'current mA ', ma), cur, zero),
    el('table', { class: 'cal-legtable' }, el('thead', {}, el('tr', {}, ...['leg', 'legmap', 'zero°', 'turns', 'current', 'trim'].map((h) => el('th', {}, h)))), body), say);
  return {
    root,
    /** cal.status's data: rev, legmap, zero (per leg or null), turns, current_ma */
    update(st) {
      bounds();
      rows.forEach((r) => {
        r.cell.textContent = dash(at(st?.legmap, r.i));
        r.zeroC.textContent = dash(at(st?.zero, r.i));
        r.turnsC.textContent = dash(at(st?.turns, r.i));
        r.currentC.textContent = dash(at(st?.current_ma, r.i));
      });
    },
  };
}
