// Which machine this page commands: the console's head (console.js): a filled badge in the machine's color (REAL red, EMU amber, SIM blue),
// its name and what it is, and on the right its state now (the sim's clock; a real machine's connection); the tab's title; and a 3 px edge along the top of
// the page: a person never mistakes the real machine's playground for the sim's.
import { el, num, put } from 'hwc/control/ui.js';

const TONE = Object.freeze({ real: 'alarm', emu: 'hot', sim: 'cool' });
const WHAT = Object.freeze({ real: 'real machine', emu: 'emulated machine', sim: 'simulated machine' });
const LINK = Object.freeze({
  connected: { text: 'connected', tone: 'fine' }, link_down: { text: 'disconnected', tone: 'alarm' }, no_device: { text: 'not plugged in', tone: 'hot' },
});

// hello, frame -> {text, tone}: pure
export function pill(hello, frame) {
  const kind = hello?.kind ?? 'sim', link = LINK[frame?.machine?.link];
  return { text: `${kind.toUpperCase()}${kind !== 'sim' && link ? ` · ${link.text}` : ''}`, tone: TONE[kind] ?? 'alarm' };
}

export function machinePill() {
  const badge = el('span', { class: 'mbadge', title: 'the machine this page commands' }, '–');
  const sub = el('span', { class: 'msub' }, '');
  const state = el('span', { class: 'mstate' }, '');
  const head = el('div', { class: 'row head' }, badge, el('div', { class: 'mtitle' }, el('b', {}, 'Stewart 2.0'), sub), state);
  const edge = el('div', { class: 'machine-edge' });
  document.body.append(edge);
  let h = null;
  return {
    head,
    kind: () => h?.kind ?? 'sim',
    hello(m) {
      h = m;
      const kind = String(m.kind ?? 'sim');
      document.title = `[${kind.toUpperCase()}] Stewart`;
      put(badge, kind.toUpperCase());
      edge.dataset.kind = kind;
      put(sub, WHAT[kind] ?? '');
    },
    frame(f) {
      if (f.sim) {
        put(state, `t ${num(f.t, 1)} s`);
        state.className = 'mstate';
        return;
      }
      const v = LINK[f.machine?.link] ?? { text: '–', tone: 'cool' };
      put(state, `● ${v.text}`);
      state.className = `mstate ${v.tone}`;
    },
  };
}
