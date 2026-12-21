// Which machine this page commands: the console's head (console.js) — a filled badge in the
// machine's color (REAL red, EMU amber, SIM blue), its name and what it is, and on the right its state now (the sim's
// clock; a real machine's link) — the tab's title, and a 3 px edge along the top of the page: a person never mistakes the
// real machine's playground for the sim's. The real machine has a LINK row too: the device and the link's counters
// (frame.machine: host/served/realframe.py machine; frame.host.link: the link's stats).
import { el, num, put } from './ui.js';

const TONE = { real: 'alarm', emu: 'hot', sim: 'cool' };
const LINK = { connected: 'connected', link_down: 'link down', no_device: 'no device' };
const LTONE = { connected: 'fine', link_down: 'alarm', no_device: 'hot' };

// hello, frame -> {text, tone}: pure
export function pill(hello, frame) {
  const kind = hello?.kind ?? 'sim', m = frame?.machine;
  const link = m?.link ? ` · ${LINK[m.link] ?? m.link}${m.link === 'link_down' && m.why ? ` (${m.why})` : ''}` : '';
  return { text: `${kind.toUpperCase()}${kind === 'sim' ? '' : link}`, tone: TONE[kind] ?? 'alarm' };
}

// frame -> the LINK row's words {state, tone, where, counts}: pure
function linkView(f) {
  const m = f?.machine, s = f?.host?.link ?? {};
  if (!m)
    return { state: '–', tone: 'cool', where: '', counts: '' };
  const n = (k) => s[k] ?? '—';  // null: the daemon has not measured it yet (host/rtclient/machine.py stats)
  return { state: LINK[m.link] ?? m.link, tone: LTONE[m.link] ?? 'hot',
    where: m.link === 'link_down' && m.why ? m.why : m.device ?? (m.sn ? `sn ${m.sn}` : m.why ?? ''),
    counts: `status ${n('status')} · dropped ${n('dropped')} · losses ${n('losses')} · reconnects ${n('reconnects')}` };
}

export function machinePill() {
  const badge = el('span', { class: 'mbadge', title: 'the machine this page commands' }, '–');
  const sub = el('span', { class: 'msub' }, '');
  const state = el('span', { class: 'mstate' }, '');
  const head = el('div', { class: 'row head' }, badge, el('div', { class: 'mtitle' }, el('b', {}, 'Stewart 2.0'), sub), state);
  const lwhere = el('div', { class: 'lword' }, '–'), counts = el('div', { class: 'lcounts' }, ''); // the state is the head's
  const link = el('div', { class: 'row link' }, el('b', {}, 'LINK'), el('div', { class: 'lbody' }, lwhere, counts));
  const edge = el('div', { class: 'machine-edge' });
  document.body.append(edge);
  let h = null;
  return {
    head, link,
    kind: () => h?.kind ?? 'sim',
    hello(m) {
      h = m;
      const kind = String(m.kind ?? 'sim');
      document.title = `[${kind.toUpperCase()}] Stewart`;
      put(badge, kind.toUpperCase());
      edge.dataset.kind = kind;
      put(sub, kind === 'sim' ? 'simulated machine' : kind === 'emu' ? 'emulated G474 firmware' : m.machineInfo?.device ?? 'real machine');
    },
    frame(f) {
      if (f.sim) {
        put(state, `t ${num(f.t, 1)} s`);
        state.className = 'mstate';
        return;
      }
      const v = linkView(f);
      put(state, `● ${v.state}`);
      state.className = `mstate ${v.tone}`;
      put(lwhere, v.where || (h?.kind === 'emu' ? 'the emulator, in this process' : '–'));
      lwhere.className = `lword ${v.tone}`;
      put(counts, v.counts);
    },
  };
}
