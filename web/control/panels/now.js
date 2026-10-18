// The Now panel (dark, the desk's): what the machine is doing, in one word
// colored by the kind of state (status.js stateOf: moving amber, holding
// green, stopped sky, off grey, fault red) — on the word, the ring and the
// collapsed title alike. The ring is a move's or a script's progress (full
// otherwise); under it how far the machine is from its target. Larger: the
// host's sentence, the simulation's speed and clock. An alarm (an error, a
// refused command) shows in every size for a while (sticky: until the next).
import { num } from '../readout.js';
import { stateOf } from '../status.js';
import { el } from '../ui.js';

const ALARM_MS = 8000;
const COLOR = { moving: '--amber', holding: '--green', stopped: '--sky', off: '--panel-muted', fault: '--red' };
const SVG = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs) => {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
};
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const told = (node, text) => { if (node.textContent !== text) node.textContent = node.title = text; };

export function nowPanel(desk) {
  const mini = el('span', { class: 'mini state', 'data-c': 'only' }, '');
  const arc = svg('circle', { r: 42, class: 'arc', transform: 'rotate(-90)', pathLength: 100, 'stroke-dasharray': '100 100' });
  const word = svg('text', { y: -1, class: 'word', 'text-anchor': 'middle' });
  const sub = svg('text', { y: 14, class: 'sub', 'text-anchor': 'middle' });
  const ring = svg('svg', { viewBox: '-56 -52 112 104', width: 150, height: 132, class: 'ring' });
  ring.append(svg('circle', { r: 42, class: 'track' }), arc, word, sub);
  const big = el('div', { class: 'big state', 'data-only': 's' }, '');
  const dist = el('b', {}, '–');
  const say = el('div', { class: 'say keep3', 'data-min': 'l' }), detail = el('div', { class: 'muted keep1', 'data-min': 'l' });
  const clock = el('div', { class: 'muted line', 'data-min': 'l' });
  const alarm = el('div', { class: 'alarm keep2' });
  const ringBox = el('div', { 'data-min': 'm', class: 'ringbox' }, ring);
  const w = desk.add({ id: 'now', kind: 'panel', title: 'Now', sizes: ['s', 'm', 'l'], widths: { s: 176, m: 196, l: 272 },
    end: [mini], body: [ringBox, big, el('div', { class: 'line' }, el('span', {}, 'to target'), dist), say, detail, clock, alarm] });
  w.root.classList.add('now');
  let state = null;

  // s: {status {text, say, detail, tone}, progress {f, label} | null, dist mm | null, deg (the largest angle off), t s}
  function update(s) {
    const st = stateOf(s.status);
    if (st !== state) { state = st; w.root.style.setProperty('--state', `var(${COLOR[st]})`); }
    const text = s.status.text.toUpperCase();
    if (word.textContent !== text) { // a long word set smaller: it stays inside the ring
      word.textContent = text;
      word.style.fontSize = `${Math.min(11, 64 / (0.62 * text.length)).toFixed(1)}px`;
    }
    put(big, text);
    put(mini, s.status.text);
    const f = s.progress ? s.progress.f : 1;
    const dash = `${(100 * Math.min(1, Math.max(0, f))).toFixed(1)} 100`;
    if (arc.getAttribute('stroke-dasharray') !== dash) arc.setAttribute('stroke-dasharray', dash);
    put(sub, s.progress ? s.progress.label : '');
    put(dist, s.dist == null ? '–' : `${num(s.dist, 2)} mm ${num(s.deg, 1)}°`);
    told(say, s.status.say ?? '');
    told(detail, s.status.detail ?? '');
    put(clock, `t ${num(s.t, 2)} s`);
  }
  // a new mode or run, or offline
  function reset(text = 'idle') {
    update({ status: { text, tone: '' }, progress: null, dist: null, t: null });
    put(clock, '');
  }
  let timer = 0, stuck = false;
  function alert(text, sticky = false) {
    told(alarm, text);
    stuck = sticky;
    clearTimeout(timer);
    if (!sticky) timer = setTimeout(() => told(alarm, ''), ALARM_MS);
  }
  reset();
  return { update, reset, alert, sticky: () => stuck };
}
