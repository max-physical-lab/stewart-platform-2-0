// A calibration's Live | Off switch (user 11-30): Live, it runs by itself and shows over time; Off, it runs on a press.
// One segmented control (look/components.css .seg), the same in every calibration window (Collision, Vision).
// The choice is remembered in this browser under `key`; without a key the state is the host's: show(v) paints it, a press asks
// (onChange), and nothing fires at the start.
import { el } from './ui.js';

/**
 * @param {{ key?: string, initial?: boolean, onChange: (live: boolean) => void, titles?: { live?: string, off?: string } }} o
 *   key: localStorage's; onChange(live): a press (and once at the start, with the remembered choice, when there is a key)
 */
export function liveSwitch({ key, initial = false, onChange, titles = {} }) {
  let live = initial;
  if (key) try { const v = localStorage.getItem(key); if (v != null) live = v === 'live'; } catch { /* private window */ }
  const b = {
    live: el('button', { type: 'button', title: titles.live ?? 'runs by itself', onclick: () => set(true) }, 'Live'),
    off: el('button', { type: 'button', title: titles.off ?? 'runs on a press', onclick: () => set(false) }, 'Off'),
  };
  const root = el('div', { class: 'seg sm liveswitch', role: 'radiogroup' }, b.live, b.off);
  const paint = () => {
    b.live.classList.toggle('on', live); b.off.classList.toggle('on', !live);
    b.live.setAttribute('aria-checked', String(live)); b.off.setAttribute('aria-checked', String(!live));
  };
  function set(v) {
    if (v === live) return;
    live = v;
    if (key) try { localStorage.setItem(key, live ? 'live' : 'off'); } catch { /* private window */ }
    paint();
    onChange(live);
  }
  paint();
  if (key) queueMicrotask(() => onChange(live));
  return { root, get: () => live, set, show: (v) => { live = !!v; paint(); } }; // show: the host's state, painted (no onChange)
}
