// A calibration's Live | Off switch (user 11-30): Live, it runs by itself and shows over time; Off, it runs on a press.
// One seg (the kit's), the same in every calibration window (Collision, Vision).
// The choice is remembered in this browser under `key` (the raw strings 'live' | 'off'); without a key the state is the host's:
// show(v) paints it, a press asks (onChange), and nothing fires at the start.
import { seg } from './ui.js';

/**
 * @param {{ key?: string, initial?: boolean, onChange: (live: boolean) => void, titles?: { live?: string, off?: string } }} o
 *   key: localStorage's; onChange(live): a press (and once at the start, with the remembered choice, when there is a key)
 */
export function liveSwitch({ key, initial = false, onChange, titles = {} }) {
  let live = initial;
  if (key)
    try {
    const v = localStorage.getItem(key);
    if (v != null)
    live = v === 'live';
  } catch { /* private window */ }
  const s = seg({
    options: [{ id: 'live', label: 'Live', title: titles.live ?? 'runs by itself' }, { id: 'off', label: 'Off', title: titles.off ?? 'runs on a press' }],
    value: live ? 'live' : 'off', onChange: (id) => set(id === 'live'), size: 'sm', label: 'Live or Off',
  });
  s.root.classList.add('liveswitch');
  function set(v) {
    if (v === live)
      return;
    live = v;
    s.set(live ? 'live' : 'off');
    if (key)
      try {
      localStorage.setItem(key, live ? 'live' : 'off');
    } catch { /* private window */ }
    onChange(live);
  }
  if (key)
    queueMicrotask(() => onChange(live));
  return { root: s.root, get: () => live, set, show: (v) => {
    live = !!v;
    s.set(live ? 'live' : 'off');
  } }; // show: the host's state, painted (no onChange)
}
