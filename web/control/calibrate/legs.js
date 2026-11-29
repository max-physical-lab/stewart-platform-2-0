// The Calibrate card's legs (docs/unify-plan/06 P3.8, 12 §3.5): one row per leg from cal.status (zero, turns, the current), and the
// writes it may make: the current (calrun.current, drives off), zero apply (calrun.zero.apply, manual: the rev the page saw), a trim
// per leg (calrun.trim, crank-level only) and the sign-off (calrun.signoff: the person's, at the playground). The page runs no
// calibration logic: each control sends its verb; a refusal comes back as the host's words (refusals.js).
import { el, tag } from '../ui.js';

const LEGS = [0, 1, 2, 3, 4, 5];
const SIGN_STATEMENT = 'wiring checked'; // calverbs.SIGN_STATEMENT: the statement a sign-off is made with
const dash = (v) => (v == null ? '–' : typeof v === 'number' ? v.toFixed(2) : String(v));
const at = (a, i) => (Array.isArray(a) ? a[i] : a);

/** @param {{ send: (m: object) => void, rev: () => (number | undefined) }} o */
export function legsCard({ send, rev }) {
  const body = el('tbody', {});
  const ma = el('input', { type: 'number', min: 100, max: 3000, step: 50, value: 800, 'aria-label': 'current, mA', class: 'cal-field' });
  const cur = tag(el('button', { class: 'btn', type: 'button', onclick: () => send({ type: 'calrun', action: 'current', ma: Number(ma.value) }) },
    'Set current'), 'calrun.current', 'cal-current');
  const zero = tag(el('button', { class: 'btn primary', type: 'button', onclick: () => send({ type: 'calrun', action: 'zero.apply',
    source: 'manual', legs: 'all', expect_rev: rev() }) }, 'Zero (manual)'), 'calrun.zero.apply', 'cal-zero-apply-manual');
  const basis = el('select', { 'aria-label': 'sign-off basis', class: 'cal-field' }, el('option', { value: 'legmap-step' }, 'legmap-step'),
    el('option', { value: 'operator' }, 'operator'));
  const sign = tag(el('button', { class: 'btn', type: 'button', title: 'signed by the person, at the playground (gui only)', onclick: () =>
    send({ type: 'calrun', action: 'signoff', statement: SIGN_STATEMENT, basis: basis.value, expect_rev: rev() }) }, 'Sign off'),
    'calrun.signoff', 'cal-signoff');
  const rows = LEGS.map((i) => {
    const cell = el('td', { 'data-leg': i }, '–'), zeroC = el('td', {}, '–'), turnsC = el('td', {}, '–'), currentC = el('td', {}, '–');
    const up = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => send({ type: 'calrun', action: 'trim', leg: i, deg: 0.1 }) }, '+'),
      'calrun.trim', `cal-trim-${i}+`);
    const down = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => send({ type: 'calrun', action: 'trim', leg: i, deg: -0.1 }) }, '−'),
      'calrun.trim', `cal-trim-${i}-`);
    const tr = el('tr', {}, el('td', {}, `leg ${i}`), cell, zeroC, turnsC, currentC, el('td', {}, up, ' ', down));
    return { i, cell, zeroC, turnsC, currentC, tr };
  });
  rows.forEach((r) => body.append(r.tr));
  const map = el('p', { class: 'cal-note' }, '');
  const status = tag(el('button', { class: 'btn sm', type: 'button', title: 'read the calibration file now', onclick: () => send({ type: 'cal', action: 'status' }) }, 'Status'), 'cal.status', 'cal-header');
  const root = el('section', { class: 'cal-legs' }, el('div', { class: 'cal-row' }, status, ma, cur, zero), el('div', { class: 'cal-row' }, basis, sign),
    map, el('table', { class: 'cal-legtable' }, el('thead', {}, el('tr', {}, ...['leg', 'legmap', 'zero°', 'turns', 'current', 'trim'].map((h) => el('th', {}, h)))), body));
  return {
    root,
    /** cal.status's data: rev, legmap, zero (per leg or null), turns, current_ma, sign {ok, msg} */
    update(st) {
      rows.forEach((r) => {
        r.cell.textContent = dash(at(st?.legmap, r.i));
        r.zeroC.textContent = dash(at(st?.zero, r.i));
        r.turnsC.textContent = dash(at(st?.turns, r.i));
        r.currentC.textContent = dash(at(st?.current_ma, r.i));
      });
      map.textContent = st?.sign ? `sign: ${st.sign.ok ? 'ok' : 'not signed'} · ${st.sign.msg ?? ''}` : '';
    },
  };
}
