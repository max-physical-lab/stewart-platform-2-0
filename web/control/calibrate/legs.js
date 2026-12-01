// The Calibrate card's legs: one row per leg from cal.status (zero, turns, the current), and the
// writes it may make: the current (calrun.current, drives off), zero apply (calrun.zero.apply, manual: the rev the page saw), a trim
// per leg (calrun.trim: an increment taken in any state, a move, Stream, Balance or Auto too: host/calrun/caltrim.py; presses add up, each
// one sent as it is pressed). Calibration writes live here only (the Legs card owns motion). Each message is built by
// verbMsg from the host's verb row (its bounds and defaults, never copied here); a refusal comes back as the host's words (refusals.js).
import { LEGS } from '../common.js';
import { button, el, numberField, tag } from '../ui.js';
import { rowOf, sendVerb } from '../verbmsg.js';

const TRIM = 0.1; // deg a press (calrun.trim)
const at = (a, i) => (Array.isArray(a) ? a[i] : a);
// each column its own form: the zero signed to 0.01°, the counts whole (a map, turns, mA are integers in the file)
const deg = (v) => (typeof v === 'number' ? `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(2)}` : '–');
const int = (v) => (typeof v === 'number' ? String(Math.round(v)).replace('-', '−') : '–');

/** a small caps heading with what belongs on its right (calibrate.css .cal-h) */
export const heading = (text, ...right) => el('div', { class: 'cal-h' }, el('h3', {}, text), ...right);

/** @param {{ send: (m: object) => void, rev: () => (number | undefined) }} o */
export function legsCard({ send, rev }) {
  const body = el('tbody', {});
  const say = el('p', { class: 'cal-note' }, '');
  // the rows are the hello's (read when used: this card is built before the hello arrives); a message is built from its row and sent; a
  // value the row's bounds refuse is said here, not sent (the host would refuse it too)
  const out = (type, action, values) => {
    say.textContent = '';
    sendVerb(send, type, action, values, (e) => { say.textContent = String(e.message ?? e); });
  };
  // a typed value is kept as typed (snap false) and an out-of-range one reaches the host's refusal (overflow): out() says it
  const ma = numberField({ label: { text: 'run current, mA', hidden: true }, min: 100, max: 3000, step: 50, value: 1000, snap: false, overflow: true,
    attrs: { class: 'cal-field num' } });
  let shown = false; // the bounds and the pre-fill once, when the hello's row is there (a poll after it must not reset what the operator typed)
  const bounds = () => {
    const r = rowOf('calrun', 'current');
    if (!r || shown) return;
    shown = true;
    ma.bounds(r.bounds.ma[0], r.bounds.ma[1]);
    ma.set(r.defaults?.ma ?? ma.get());
  };
  // an emptied box is blank until it is typed in again: the kit repaints the box to the value in effect on blur, so the blank is kept here.
  // A blank (or any non-finite) value is never sent: verbMsg refuses it with the bounds message, as for an out-of-range value
  let blank = false;
  ma.input.addEventListener('input', () => { blank = ma.input.value.trim() === ''; });
  // the change settles the box (the kit repaints it), so the blank is over once its bounds message is out: the Set after it sends the box's value.
  // DECISION (do not change): Set sends what the box shows. Blur refills the box with the last value and the bounds message is shown; the next
  // Set sends that visible value. A blank box sends nothing on the change itself (the NaN is refused with the bounds message, not sent as a value).
  ma.input.addEventListener('change', () => { if (blank) { out('calrun', 'current', { ma: NaN }); blank = false; } });
  const cur = tag(button('Set', () => out('calrun', 'current', { ma: blank ? NaN : ma.get() }), { size: 'sm', title: 'the drives\' run current (drives off)' }),
    'calrun.current', 'cal-current');
  const zero = tag(button('Zero all legs', () => out('calrun', 'zero.apply', { source: 'manual', legs: 'all', expect_rev: rev() }),
    { variant: 'primary', size: 'sm', title: 'zero every leg where it stands (the file\'s rev you see)' }), 'calrun.zero.apply', 'cal-zero-apply-manual');
  const status = tag(button('Reload', () => sendVerb(send, 'cal', 'status'), { variant: 'quiet', size: 'sm', title: 'read the calibration file now' }),
    'cal.status', 'cal-header');
  const rows = LEGS.map((i) => {
    const cells = { map: el('td', { class: 'n' }, '–'), zero: el('td', { class: 'n' }, '–'), turns: el('td', { class: 'n' }, '–'), current: el('td', { class: 'n' }, '–') };
    const down = tag(button('−', () => out('calrun', 'trim', { leg: i, deg: -TRIM }), { size: 'sm', title: `leg ${i}: −${TRIM}° (any state: the leg moves by it)`,
      attrs: { 'aria-label': `leg ${i} trim −${TRIM}°` } }), 'calrun.trim', `cal-trim-${i}-`);
    const up = tag(button('+', () => out('calrun', 'trim', { leg: i, deg: TRIM }), { size: 'sm', title: `leg ${i}: +${TRIM}° (any state: the leg moves by it)`,
      attrs: { 'aria-label': `leg ${i} trim +${TRIM}°` } }), 'calrun.trim', `cal-trim-${i}+`);
    const tr = el('tr', {}, el('th', { scope: 'row' }, String(i)), cells.map, cells.zero, cells.turns, cells.current,
      el('td', { class: 'trim' }, el('span', { class: 'cal-trim' }, down, up)));
    return { i, cells, tr };
  });
  rows.forEach((r) => body.append(r.tr));
  const head = el('tr', {}, ...[['leg', 'leg'], ['map', 'the drive (CAN id) on this leg'], ['zero °', 'the encoder zero error, crank deg'],
    ['turns', 'whole motor turns of the homing'], ['mA', 'the drive\'s run current'], [`trim ±${TRIM}°`, 'move the leg by the step, in any state (an increment: presses add up)']]
    .map(([h, title], k) => el('th', { title, class: k > 0 && k < 5 ? 'n' : k === 5 ? 'trim' : '' }, h)));
  const root = el('section', { class: 'cal-legs' },
    heading('Legs', status),
    el('div', { class: 'cal-scroll' }, el('table', { class: 'cal-legtable' }, el('thead', {}, head), body)),
    el('div', { class: 'cal-bar' }, zero,
      el('label', { class: 'cal-inline', title: 'the drives\' run current (calrun.current: drives off)' }, el('span', {}, 'Run current'),
        el('span', { class: 'cal-unit' }, ma.root, el('span', {}, 'mA')), cur)),
    say);
  return {
    root,
    /** cal.status's data: rev, legmap, zero (per leg or null), turns, current_ma */
    update(st) {
      bounds();
      rows.forEach((r) => {
        r.cells.map.textContent = int(at(st?.legmap, r.i));
        r.cells.zero.textContent = deg(at(st?.zero, r.i));
        r.cells.turns.textContent = int(at(st?.turns, r.i));
        r.cells.current.textContent = int(at(st?.current_ma, r.i));
      });
    },
  };
}
