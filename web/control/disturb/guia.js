// Prototype A, the icon dock: the Disturb card is a column of large pictograms, each with its little looping motion;
// pointing at one lights the matching surface in the 3D view; the live number is a badge on the icon that is acting.
import { GESTURES, SURFACE, activeOf, icon } from './gicons.js';

const fmt = (s) => (s.f ? `${s.f.toFixed(1)}Hz` : s.phase === 'charge' ? `${Math.round(100 * s.frac)}%` : s.level === undefined ? '' : `${+s.level.toPrecision(2)}`);

// ctx: {win, hover(key|null), copy(), stop(), weight(el)}
export function mountA(ctx) {
  const root = document.createElement('div');
  root.className = 'gui gui-a-dock';
  const cells = {};
  for (const g of GESTURES) {
    const c = document.createElement('div');
    c.className = 'g-ic';
    c.innerHTML = `${icon(g, 30)}<span class="g-badge"></span>`;
    c.addEventListener('pointerenter', () => ctx.hover(SURFACE[g]));
    c.addEventListener('pointerleave', () => ctx.hover(null));
    root.append(c);
    cells[g] = c;
  }
  const tools = document.createElement('div');
  tools.className = 'g-tools';
  for (const [n, fn] of [['copy', ctx.copy], ['stop', ctx.stop]]) {
    const b = document.createElement('div');
    b.className = 'g-ic g-tool';
    b.innerHTML = icon(n, 20);
    b.addEventListener('click', fn);
    tools.append(b);
  }
  root.append(tools);
  ctx.weight(cells.weight);
  ctx.win.root.classList.add('gui-a');
  ctx.win.root.querySelector('.body').prepend(root);
  return {
    state(s) {
      const on = activeOf(s);
      for (const g of GESTURES) {
        cells[g].classList.toggle('on', g === on);
        cells[g].querySelector('.g-badge').textContent = g === on && s ? fmt(s) : '';
      }
    },
    said() {},
  };
}
