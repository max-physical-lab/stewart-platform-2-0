// The Disturb card as an icon dock: a column of large pictograms, each with its little looping motion (CSS, gestui.css);
// pointing at one lights the matching surface in the 3D view; the live number is a badge on the icon being used (a
// frequency while the hand wiggles, with the loop icon cueing L). The gestures are the Disturb tool's (the top bar's
// switch, pointer.js) and dim while Move is picked. Below: copy the last load as a command, end every load, and "more" —
// the recipes, the responses and the charts.
import { GESTURES, SURFACE, activeOf, icon } from './gicons.js';

const fmt = (s) => (s.f1 ? `${s.f.toFixed(1)}→${s.f1.toFixed(1)}Hz` : s.f ? `${s.f.toFixed(1)}Hz` : s.phase === 'charge' ? `${Math.round(100 * s.frac)}%` : s.level === undefined ? '' : `${+s.level.toPrecision(2)}`);

// ctx: {win, router (pointer.js), busy() (a press is live), hover(surface | null), copy(), copyable (is there a load yet), stop(),
// weight(el)}; state(s): gesture.js's `ui`; copyable(has): there is a load to copy now
export function mountDock(ctx) {
  const root = document.createElement('div');
  root.className = 'gui gui-a-dock';
  const cells = {};
  ctx.router.onTool((t) => root.classList.toggle('inert', t === 'move')); // the gestures are Disturb's: dim in Move
  for (const g of GESTURES) {
    const c = document.createElement('div');
    c.className = 'g-ic';
    c.innerHTML = `${icon(g, 30)}<span class="g-badge"></span>`;
    c.addEventListener('pointerenter', () => { if (!ctx.busy()) ctx.hover(SURFACE[g]); }); // not while a press has the surface lit
    c.addEventListener('pointerleave', () => { if (!ctx.busy()) ctx.hover(null); });
    root.append(c);
    cells[g] = c;
  }
  const tools = document.createElement('div');
  tools.className = 'g-tools';
  const tool = (name, fn) => {
    const b = document.createElement('div');
    b.className = 'g-ic g-tool';
    b.innerHTML = icon(name, 20);
    b.addEventListener('click', () => fn(b));
    tools.append(b);
    return b;
  };
  const copy = tool('copy', ctx.copy);
  copy.classList.toggle('na', !ctx.copyable);
  tool('stop', ctx.stop);
  tool('more', (b) => { b.classList.toggle('toggled', ctx.win.root.classList.toggle('open')); });
  root.append(tools);
  ctx.weight(cells.weight);
  ctx.win.root.classList.add('gui-a');
  ctx.win.root.querySelector('.body').prepend(root);
  return {
    copyable: (has) => copy.classList.toggle('na', !has),
    state(s) {
      const on = activeOf(s);
      for (const g of GESTURES) {
        cells[g].classList.toggle('on', g === on);
        cells[g].classList.toggle('cue', g === 'loop' && s?.phase === 'drag' && !!s.f);
        cells[g].querySelector('.g-badge').textContent = g === on && s ? fmt(s) : '';
      }
    },
  };
}
