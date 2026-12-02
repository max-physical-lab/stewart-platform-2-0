// The Compare window: the shadow's numbers on the desk, beside the instruments. Small: the state chip, the
// window's rms and its delay. Medium: each leg's residual (res.now, web/control/panels/legbars.js), the window's max and bias, the pose residual,
// the anchor's age, coverage and lag, what the shadow does not model, a 10 s chart of the shadow's residual and the command lag, and
// Shadow on/off (the `shadow` verb, free). Shown only where the host has a shadow (configure); a sim page never builds it.
// Angles arrive in radians (the metrics module) and are shown in degrees.
import { setVar } from '../style.js';
import { DEG_PER_RAD } from '../../shared/units.js';
import { timeChart } from '../chart/timechart.js';
import { legBars, legLag } from '../panels/legbars.js';
import { num } from 'hwc/ui/format.js';
import { button, el, put } from '../ui.js';
import { inlineNote } from '../notice/index.js';
import { cmd } from '../proto/cmd.js';
import { bindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';

const LEG_SCALE = 0.5; // deg: a leg's residual bar's full width
const TONE = { tracking: 'ok', drift: 'alarm', uncal: 'hot', warming: 'hot', paused: 'hot', lost: 'muted', off: 'muted' };
const deg = (x) => (x == null ? null : x * DEG_PER_RAD);

// the block's words: the chip's text and tone (pure)
export function stateWords(s) {
  if (!s) return { text: 'OFF', tone: 'muted' };
  if (s.state === 'uncal') return { text: 'UNCAL', tone: TONE.uncal };
  return { text: String(s.state ?? 'off').toUpperCase(), tone: TONE[s.state] ?? 'muted' };
}

// the window's summary numbers of a block (pure): rms and delay in their units, degrees and milliseconds, null where unknown
export function summary(s) {
  const r = s?.res ?? {};
  return { rms: deg(r.rms), max: deg(r.max), bias: deg(r.bias), delay: r.delay_ms ?? null, n: r.n ?? 0,
    pose: r.pose ?? null, age: s?.anchor?.age_s ?? null, coverage: s?.cost?.coverage ?? null, lag: s?.lag_s ?? null,
    unmodeled: s?.unmodeled ?? null, legs: r.now ?? null, rt: s?.cost?.rt ?? null };
}

/** @param {object} desk  @param {{ send: Function, feed: object, gate?: object }} o  send: the link's (a `shadow` command); feed: the shared time feed; gate: the page's gate (its toggle waits for it) */
export function compareWindow(desk, { send, feed, gate = openGate() }) {
  const chip = el('span', { class: 'chip muted' }, 'OFF');
  const rms = el('span', { class: 'val' }, '–'), delay = el('span', { class: 'val' }, '–');
  const legBox = el('div', { class: 'legs' }), legs = legBars(legBox, { label: (i) => `L${i}` });
  const extra = el('div', { class: 'muted' }, '');
  // a refused shadow command (the press, or the hello's auto-on) is said on this window
  const say = inlineNote();
  const refused = (msg) => say.set(msg, 'bad');
  let next = 'off'; // the toggle's verb (shadow on | off): the frame's; its gate reason is the verb's (both are lease-free, not paused-ok rows)
  const btn = bindLock(button('shadow off', () => cmd.run(send, 'shadow', next, {}, (r) => refused(r.message)),
    { attrs: { class: 'shadow-tag' } }), gate, () => `shadow.${next}`);
  const canvas = el('canvas');
  timeChart(canvas, feed, { unit: '°', range: { floor: 0.2 }, ticks: (lo, hi) => [lo, hi], series: [
    { get: (b) => b.shadowRms, color: '--amber', label: (b) => num(b.shadowRms, 3) },
    { get: (b) => b.cmdLagRms, color: '--sky', label: (b) => num(b.cmdLagRms, 3) }] });
  const win = desk.add({ id: 'compare', kind: 'panel', title: 'Compare', sizes: ['s', 'm'], widths: { s: 250, m: 300 },
    end: [chip], body: [
      el('div', { class: 'meters' }, el('div', { class: 'meter' }, el('span', { class: 'muted' }, 'rms'), rms),
        el('div', { class: 'meter' }, el('span', { class: 'muted' }, 'delay'), delay)),
      el('div', { 'data-min': 'm' }, el('div', { class: 'muted' }, 'residual per leg (deg)'), legBox, extra,
        el('div', { class: 'row' }, btn, say.root), setVar(el('div', { class: 'chart', 'data-min': 'm' }, canvas), '--chart-h', '72px')),
    ] });
  win.show(false);
  return {
    /** the hello: shown where the host has a shadow */
    configure(on) { win.show(on); },
    status: say, // the window's one status line (web/control/window/defineWindow.js)
    /** a refused shadow command: the words on this window */
    refused,
    /** a frame: the chip, the numbers, the legs, the note */
    frame(f) {
      const s = f?.shadow ?? null, w = stateWords(s), m = summary(s);
      put(chip, w.text); chip.className = `chip ${w.tone}`;
      put(rms, m.rms == null ? '–' : `${num(m.rms, 3)}°`);
      put(delay, m.delay == null ? '–' : `${num(m.delay, 1)} ms`);
      const per = m.legs ? m.legs.map((x) => deg(x)) : null;
      legs.update(per, LEG_SCALE);
      put(extra, `max ${num(m.max, 2)}° · bias ${num(m.bias, 3)}° · ${m.n} reads · lag ${num(m.lag, 2)} s · coverage ${num(m.coverage, 2)}`
        + `${m.age == null ? '' : ` · anchored ${num(m.age, 1)} s ago`}${m.unmodeled ? ` · unmodelled: ${m.unmodeled}` : ''}`);
      next = s && s.state !== 'off' ? 'off' : 'on';
      put(btn, s && s.state !== 'off' ? 'shadow off' : 'shadow on');
    },
    /** the feed's fields for a frame: the shadow's rms and the command lag's, both in degrees (null where unknown) */
    sample(f) {
      const s = f?.shadow ?? null;
      return { shadowRms: deg(s?.res?.rms ?? null), cmdLagRms: legLag(f?.host)?.rms ?? null };
    },
  };
}
