// Prototype B, in the scene: almost no panel. A glyph follows the pointer (the hammer on the plate, a turn on the rim,
// wind on the ball, waves on the table) and a ring around it fills with the force; the recipe shows as a pill while a
// load acts; a corner cluster holds the weight, copy, stop and "?" (a one-screen pictogram sheet, no sentences).
import { GESTURES, SURFACE, activeOf, icon } from './gicons.js';

const GLYPH = { plate: 'hit', rim: 'twist', ball: 'wind', table: 'shake' };
const KEYS = [['hit', 'click'], ['push', 'drag'], ['twist', 'rim · Alt'], ['wind', 'ball'], ['shake', 'table'], ['loop', 'wiggle · L'], ['weight', 'drop']];
const R = 21, C = 2 * Math.PI * R;

// ctx: {win, stage, hover(key|null), copy(), stop(), weight(el)}
export function mountB(ctx) {
  ctx.win.root.classList.add('gui-b'); // the window stays out of sight
  const cur = document.createElement('div');
  cur.className = 'gb-cursor';
  cur.hidden = true;
  cur.innerHTML = `<svg class="gb-gauge" viewBox="-26 -26 52 52" width="60" height="60"><circle r="${R}" class="bg"/><circle r="${R}" class="fg" stroke-dasharray="${C}" stroke-dashoffset="${C}" transform="rotate(-90)"/></svg><span class="gb-glyph"></span>`;
  const pill = document.createElement('div');
  pill.className = 'gb-pill';
  pill.hidden = true;
  const dock = document.createElement('div');
  dock.className = 'gb-dock';
  const mk = (name, fn) => { const b = document.createElement('div'); b.className = 'g-ic'; b.innerHTML = icon(name, 22); if (fn) b.addEventListener('click', fn); dock.append(b); return b; };
  const w = mk('weight');
  mk('copy', ctx.copy);
  mk('stop', ctx.stop);
  const sheet = document.createElement('div');
  sheet.className = 'gb-sheet';
  sheet.hidden = true;
  sheet.innerHTML = KEYS.map(([g, k]) => `<div class="g-tile">${icon(g, 52)}<kbd>${k}</kbd></div>`).join('');
  mk('help', () => { sheet.hidden = !sheet.hidden; });
  sheet.addEventListener('click', () => { sheet.hidden = true; });
  ctx.weight(w);
  ctx.stage.append(cur, pill, dock, sheet);
  const fg = cur.querySelector('.fg'), glyph = cur.querySelector('.gb-glyph');
  let shown = '';
  return {
    state(s) {
      if (!s) { cur.hidden = true; return; }
      const g = s.phase === 'loop' || (s.phase === 'drag' && s.f) ? 'loop' : s.phase === 'drag' && s.key === 'plate' ? 'push' : GLYPH[s.key] ?? 'hit';
      if (g !== shown) { glyph.innerHTML = icon(g, 22); shown = g; }
      cur.hidden = false;
      cur.style.left = `${s.x + 30}px`;
      cur.style.top = `${s.y + 30}px`;
      fg.setAttribute('stroke-dashoffset', String(C * (1 - Math.min(1, s.frac ?? 0))));
      cur.classList.toggle('full', !!s.full || (s.frac ?? 0) >= 0.999);
      cur.classList.toggle('hover', s.phase === 'hover');
    },
    said(text, live) {
      pill.hidden = !live;
      const t = text.split(' @')[0];
      if (live && pill.textContent !== t) pill.textContent = t;
    },
  };
}
