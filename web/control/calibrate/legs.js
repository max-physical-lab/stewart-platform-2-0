// The Calibrate card reads zero, turns and current for each leg. Run current can be changed with the drives off.
import { bindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { LEGS } from '../common.js';
import { UNKNOWN, button, el, int, num, numberField, signed, table, tag } from '../ui.js';
import { rowBounds, rowDefault, rowOf } from '../verbmsg.js';
import { cmd } from '../proto/cmd.js';
import { inlineNote } from '../notice/index.js';

const at = (a, i) => (Array.isArray(a) ? a[i] : a);
// each column its own form: the zero signed to 0.01° (a value that rounds to zero has no sign), the counts whole (a map, turns, mA are
// integers in the file); a value that is not a number is the dash
const deg = (v) => (typeof v === 'number' ? signed(v, 2) : UNKNOWN);
const count = (v) => (typeof v === 'number' ? int(v) : UNKNOWN);

/** How crooked the stored IMU sits, in words (cal.status's `imu`: host/cal/imuid.py summary): the board's turns about the plate's axes against the
 * CAD's frame (with the sds when the record has them), the base's level, the record it rests on. Empty with no IMU calibration. */
function imuWords(imu) {
  if (!imu || !Array.isArray(imu.board_deg) || !Array.isArray(imu.base_level_deg))
    return '';
  const sd = Array.isArray(imu.board_sd_deg) ? imu.board_sd_deg : [];
  const ax = ['x', 'y', 'z'].map((a, i) => `${a} ${deg(imu.board_deg[i])}${typeof sd[i] === 'number' ? `±${num(sd[i], 2)}` : ''}`).join(' ');
  const rest = [imu.runs ? `${imu.runs} runs` : null, imu.source].filter(Boolean).join(', ');
  const stale = imu.fresh?.stale ? ` · STALE: ${[...new Set(imu.fresh.changed_after.flatMap((c) => c.keys))].join(', ')} changed since rev ${imu.fresh.fitted_at_rev}` : '';
  return `IMU board leans ${num(imu.normal_lean_deg, 2)}° from the plate (turns about the plate's ${ax}°); base level ${deg(imu.base_level_deg[0])} ${deg(imu.base_level_deg[1])}°${rest ? ` · ${rest}` : ''}${stale}`;
}

// the run-current box until the hello's calrun.current row arrives (its bounds and default then replace these): the host's currents
// (host/base/currents.py: CURRENT_MIN, CURRENT_MAX, CURRENT_PAGE_DEFAULT), pinned to them by tests/control_legs_card.test.mjs
export const CURRENT_BOX = { min: 100, max: 3000, value: 1000 };

/** a small caps heading with what belongs on its right (calibrate.css .cal-h) */
export const heading = (text, ...right) => el('div', { class: 'cal-h' }, el('h3', {}, text), ...right);

/** @param {{ send: (m: object) => void, gate?: import('../gate/gate.js').Gate }} o */
export function legsCard({ send, gate = openGate() }) {
  const say = inlineNote(1); // the card's note (form 1): a refusal is alert
  say.root.classList.add('cal-note');
  // the rows are the hello's (read when used: this card is built before the hello arrives); a message is built from its row and sent; a
  // value the row's bounds refuse is said here, not sent (the host would refuse it too)
  const out = (type, action, values) => {
    say.clear();
    cmd.run(send, type, action, values, (r) => {
      say.set(r.message, 'bad');
    });
  };
  // a typed value is kept as typed (snap false) and an out-of-range one reaches the host's refusal (overflow): out() says it
  const ma = numberField({ label: { text: 'run current, mA', hidden: true }, min: CURRENT_BOX.min, max: CURRENT_BOX.max, step: 50, value: CURRENT_BOX.value, snap: false, overflow: true,
    attrs: { class: 'cal-field num' } });
  let shown = false; // the bounds and the pre-fill once, when the hello's row is there (a poll after it must not reset what the operator typed)
  const bounds = () => {
    const r = rowOf('calrun', 'current');
    if (!r || shown)
      return;
    shown = true;
    const b = rowBounds(r, 'ma');
    ma.bounds(b[0], b[1]);
    ma.set(rowDefault(r, 'ma') ?? ma.get());
  };
  // an emptied box is blank until it is typed in again: the kit repaints the box to the value in effect on blur, so the blank is kept here.
  // A blank (or any non-finite) value is never sent: verbMsg refuses it with the bounds message, as for an out-of-range value
  let blank = false;
  ma.input.addEventListener('input', () => {
    blank = ma.input.value.trim() === '';
  });
  // the change settles the box (the kit repaints it), so the blank is over once its bounds message is out: the Set after it sends the box's value.
  // DECISION (do not change): Set sends what the box shows. Blur refills the box with the last value and the bounds message is shown; the next
  // Set sends that visible value. A blank box sends nothing on the change itself (the NaN is refused with the bounds message, not sent as a value).
  ma.input.addEventListener('change', () => {
    if (blank) {
    out('calrun', 'current', { ma: NaN });
    blank = false;
  }
  });
  const cur = tag(button('Set', () => out('calrun', 'current', { ma: blank ? NaN : ma.get() }), { size: 'sm', title: 'the drives\' run current (drives off)' }),
    'calrun.current', 'cal-current');
  bindLock(cur, gate, 'calrun.current');
  const status = tag(button('Reload', () => out('cal', 'status'), { variant: 'quiet', size: 'sm', title: 'read the calibration file now' }),
    'cal.status', 'cal-header');
  const grid = table({ label: 'Legs', rowHeadLabel: 'leg', className: 'cal-legtable', rows: LEGS, rowHead: (i) => String(i),
    columns: [
      { key: 'map', label: 'map', title: 'the drive (CAN id) on this leg', num: true },
      { key: 'zero', label: 'zero °', title: 'the encoder zero error, crank deg', num: true },
      { key: 'turns', label: 'turns', title: 'whole motor turns of the homing', num: true },
      { key: 'current', label: 'mA', title: 'the drive\'s run current', num: true },
    ] });
  const imu = el('p', { class: 'cal-note cal-imu' });
  const root = el('section', { class: 'cal-legs' },
    heading('Legs', status),
    el('div', { class: 'cal-scroll' }, grid.root),
    imu,
    el('div', { class: 'cal-bar' },
      el('label', { class: 'cal-inline', title: 'the drives\' run current (calrun.current: drives off)' }, el('span', {}, 'Run current'),
        el('span', { class: 'cal-unit' }, ma.root, el('span', {}, 'mA')), cur)),
    say.root);
  return {
    root,
    /** cal.status's data: rev, legmap, zero (per leg or null), turns, current_ma, imu (how crooked the IMU sits) */
    update(st) {
      bounds();
      for (const i of LEGS) {
        grid.set(i, 'map', count(at(st?.legmap, i)));
        grid.set(i, 'zero', deg(at(st?.zero, i)));
        grid.set(i, 'turns', count(at(st?.turns, i)));
        grid.set(i, 'current', count(at(st?.current_ma, i)));
      }
      imu.textContent = imuWords(st?.imu);
    },
  };
}
