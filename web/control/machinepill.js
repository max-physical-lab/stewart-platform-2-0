// Which machine this page commands (04 §7.6; 13 §A7): the pill in the top bar, the tab's title and a 3 px edge along the
// top of the page (REAL red, EMU amber, SIM blue): a person never mistakes the real machine's playground for the sim's.
// hello.kind (sim | emu | real); frame.machine.link (connected | link_down | no_device: P1.13; absent before it).
import { el } from './ui.js';

const TONE = { real: 'alarm', emu: 'hot', sim: 'cool' };
const LINK = { connected: 'connected', link_down: 'link down', no_device: 'no device' };

// hello, frame -> {text, tone}: pure
export function pill(hello, frame) {
  const kind = hello?.kind ?? 'sim', m = frame?.machine;
  const link = m?.link ? ` · ${LINK[m.link] ?? m.link}${m.link === 'link_down' && m.why ? ` (${m.why})` : ''}` : '';
  return { text: `${kind.toUpperCase()}${kind === 'sim' ? '' : link}`, tone: TONE[kind] ?? 'alarm' };
}

export function machinePill() {
  const word = el('span', { class: 'mpill', title: 'the machine this page commands' }, '–');
  const edge = el('div', { class: 'machine-edge' });
  const root = el('div', { class: 'sec machine' }, word);
  document.body.append(edge);
  let h = null, last = '';
  const paint = (f) => {
    const v = pill(h, f);
    if (v.text + v.tone === last) return;
    last = v.text + v.tone;
    word.textContent = v.text;
    word.className = `mpill ${v.tone}`;
    edge.dataset.kind = h?.kind ?? 'sim';
  };
  return {
    root,
    hello(m) { h = m; document.title = `[${String(m.kind ?? 'sim').toUpperCase()}] Stewart`; paint(null); },
    frame: (f) => paint(f),
  };
}
