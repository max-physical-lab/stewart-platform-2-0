// The Calibrate workspace's legs card (docs/unify-plan/06 P3.8, 12 §3.5): one row per leg (its legmap, sign, turns, zero, current,
// signed), and the verbs that change them: current (drives off only), trim (crank-level only: hello.verbs), zero apply (manual; its
// source's widget), signoff (the person's: gui only, 12 §3.5). The page runs no calibration logic: each button sends its verb; the
// host says what may be done, and the why of a gate reads here (`why`, from status). Rows come from the cal status (legs[]).
import { el, tag } from '../ui.js';

const LEGS = [0, 1, 2, 3, 4, 5];
const dash = (v) => (v == null ? '–' : String(v));

/** @param {{ send: (m: object) => void }} o */
export function legsCard({ send }) {
  const body = el('tbody', {});
  const cur = tag(el('button', { class: 'btn', type: 'button', onclick: () => send({ type: 'calrun', action: 'current', ma: [] }) },
    'Current…'), 'calrun.current', 'cal-current');
  const zero = tag(el('button', { class: 'btn primary', type: 'button', onclick: () => send({ type: 'calrun', action: 'zero.apply',
    source: 'manual' }) }, 'Zero (manual)'), 'calrun.zero.apply', 'cal-zero-apply-manual');
  const sign = tag(el('button', { class: 'btn', type: 'button', title: 'signed by the person, at the machine (gui only)' }, 'Sign off…'),
    'calrun.signoff', 'cal-signoff');
  const trims = LEGS.map((i) => [
    tag(el('button', { class: 'btn sm', type: 'button', onclick: () => send({ type: 'calrun', action: 'trim', leg: i, deg: 0.1 }) }, '+'),
      'calrun.trim', `cal-trim-${i}+`),
    tag(el('button', { class: 'btn sm', type: 'button', onclick: () => send({ type: 'calrun', action: 'trim', leg: i, deg: -0.1 }) }, '−'),
      'calrun.trim', `cal-trim-${i}-`),
  ]);
  const rows = LEGS.map((i) => {
    const f = {}, cell = (name) => (f[name] = el('td', { 'data-f': name }, '–'));
    const cells = [el('td', {}, `leg ${i}`), cell('legmap'), cell('sign'), cell('turns'), cell('zero'), cell('current'), cell('signed'),
      el('td', {}, ...trims[i])];
    return { i, f, tr: el('tr', {}, ...cells) };
  });
  rows.forEach((r) => body.append(r.tr));
  const root = el('section', { class: 'legs' }, el('div', { class: 'row' }, cur, zero, sign),
    el('table', { class: 'legtable' }, el('thead', {}, el('tr', {}, ...['leg', 'legmap', 'sign', 'turns', 'zero°', 'current', 'signed', 'trim'].map((h) => el('th', {}, h)))), body));
  return {
    root,
    /** a cal status's legs[] (one object per leg: legmap, sign, turns, zero, current, signed) and its gates' why */
    update(status) {
      const legs = status?.legs ?? [];
      rows.forEach((r) => {
        const d = legs[r.i] ?? {};
        for (const [k, v] of Object.entries({ legmap: d.legmap, sign: d.sign, turns: d.turns, zero: d.zero, current: d.current,
          signed: d.signed == null ? null : (d.signed ? 'yes' : 'no') })) r.f[k].textContent = dash(v);
      });
      zero.disabled = !status?.gates?.zero?.ok; zero.title = status?.gates?.zero?.why ?? '';
      cur.disabled = !status?.gates?.current?.ok; cur.title = status?.gates?.current?.why ?? '';
    },
  };
}
