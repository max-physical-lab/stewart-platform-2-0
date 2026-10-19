// Prototype C, gesture cards: the Disturb card is a 2 × 3 grid of illustrated tiles (a pictogram each, one word); the
// tile being used lights up and shows a live gauge — how much of the cap the hand has, and a frequency when it wiggles.
import { GESTURES, SURFACE, activeOf, icon } from './gicons.js';

const WORD = { hit: 'Hit', push: 'Push', twist: 'Twist', wind: 'Wind', shake: 'Shake', weight: 'Weight', loop: 'Loop' };
const TILES = GESTURES.filter((g) => g !== 'loop');

// ctx: {win, hover(key|null), copy(), stop(), weight(el)}
export function mountC(ctx) {
  const root = document.createElement('div');
  root.className = 'gui gui-c-grid';
  const cells = {};
  for (const g of TILES) {
    const c = document.createElement('div');
    c.className = 'g-tile';
    c.innerHTML = `<div class="g-art">${icon(g, 44)}</div><div class="g-gauge"><i></i></div><div class="g-word">${WORD[g]}</div><span class="g-badge"></span><kbd class="g-key"></kbd>`;
    c.addEventListener('pointerenter', () => ctx.hover(SURFACE[g]));
    c.addEventListener('pointerleave', () => ctx.hover(null));
    root.append(c);
    cells[g] = c;
  }
  cells.push.querySelector('.g-key').textContent = 'L';
  const tools = document.createElement('div');
  tools.className = 'g-tools g-tools-c';
  for (const [n, fn] of [['copy', ctx.copy], ['stop', ctx.stop]]) {
    const b = document.createElement('div');
    b.className = 'g-ic g-tool';
    b.innerHTML = icon(n, 20);
    b.addEventListener('click', fn);
    tools.append(b);
  }
  ctx.weight(cells.weight);
  ctx.win.root.classList.add('gui-c');
  ctx.win.root.querySelector('.body').prepend(root, tools);
  return {
    state(s) {
      const on = activeOf(s), tile = on === 'loop' ? 'push' : on;
      for (const g of TILES) {
        const c = cells[g], here = g === tile;
        c.classList.toggle('on', here);
        c.classList.toggle('looping', here && on === 'loop');
        c.querySelector('.g-gauge i').style.width = here && s ? `${Math.round(100 * Math.min(1, s.frac ?? 0))}%` : '0%';
        c.querySelector('.g-badge').textContent = here && s?.f ? `${s.f.toFixed(1)} Hz` : '';
      }
    },
    said() {},
  };
}
