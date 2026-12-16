// The Now panel (dark, the desk's): what the machine is doing, in one word
// colored by the kind of state (web/control/status.js kindOf: moving amber, holding
// green, stopped sky, off grey, fault red) — on the word, the ring and the
// collapsed title alike. The ring is a move's or a script's progress (full
// otherwise); under it how far the machine is from its target. Larger: the
// host's sentence, the simulation's speed and clock. An alarm (an error, a
// refused command) shows in every size for a while (sticky: until the next).
import { setVar } from '../style.js';
import { kindOf } from '../status.js';
import { svg } from 'hwc/ui/dom.js';
import { el, num, put, round } from '../ui.js';
import { notice, stateWord } from '../notice/index.js';
import { policy } from '../policy.js';

const COLOR = { moving: '--amber', holding: '--green', stopped: '--sky', off: '--panel-muted', fault: '--red', unknown: '--panel-muted' };
const told = (node, text) => {
  stateWord(node, text);
  node.title = text;
};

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
  const alarm = notice({ level: 'assertive', className: 'alarm keep2' }); // the Now alarm: a refusal or an error, role=alert (form 4)
  const ringBox = el('div', { 'data-min': 'm', class: 'ringbox' }, ring);
  const w = desk.add({ id: 'now', kind: 'panel', title: 'Now', pinned: true, sizes: ['s', 'm', 'l'], widths: { s: 176, m: 196, l: 272 },
    end: [mini], body: [ringBox, big, el('div', { class: 'line' }, el('span', {}, 'to target'), dist), say, detail, clock, alarm.root] });
  w.root.classList.add('now');
  let state = null;

  // s: {status {text, say, detail, tone}, progress {f, label} | null, dist mm | null, deg (the largest angle off), t s}
  function update(s) {
    const st = kindOf(s.status);
    if (st !== state) {
      state = st;
      setVar(w.root, '--state', `var(${COLOR[st]})`);
    }
    const text = s.status.text.toUpperCase();
    if (word.textContent !== text) { // a long word set smaller: it stays inside the ring
      stateWord(word, text);
      setVar(word, '--word-size', `${round(Math.min(11, 64 / (0.62 * text.length)), 1)}px`);
    }
    put(big, text);
    put(mini, s.status.text);
    const f = s.progress ? s.progress.f : 1;
    const dash = `${round(100 * Math.min(1, Math.max(0, f)), 1)} 100`;
    if (arc.getAttribute('stroke-dasharray') !== dash)
      arc.setAttribute('stroke-dasharray', dash);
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
  let stuck = false;
  // a sticky alarm holds until the next one; else it clears after policy.notice.alarm
  function alert(text, sticky = false) {
    stuck = sticky;
    if (text === '') {
      alarm.clear();
      return;
    }
    alarm.show(text, { sticky, ms: policy.notice.alarm, onEnd: () => {
      stuck = false;
    } });
  }
  reset();
  // the window's one status line (web/control/window/defineWindow.js): the Now panel's alarm (form 4); a refusal of another window lands here as an alert
  return { update, reset, alert, sticky: () => stuck, status: { set: (t) => alert(t), clear: () => alert('') } };
}
