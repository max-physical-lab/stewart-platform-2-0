// Small DOM builders for the user's control panel (control.html). Each
// returns its root element plus the accessors the panel needs; styling lives
// in look/components.css.
import { background, clamp } from './band.js';

export function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  e.append(...children.filter((c) => c != null));
  return e;
}

export const heading = (text) => el('h2', {}, text);

// A light control card (look/components.css .card) with a small-caps title.
export const card = (title, ...children) => el('section', { class: 'card' }, heading(title), ...children);

export function button(label, onclick, primary = false) {
  return el('button', { class: primary ? 'btn primary' : 'btn', onclick }, label);
}

export const buttons = (...bs) => el('div', { class: 'buttons' }, ...bs);

// Range slider + number box kept in sync. onInput fires while dragging or
// typing; onChange once the value settles (release / enter / blur). An
// emptied or invalid box falls back to the value in effect. band({lo, hi},
// soft) | band(null): the wall the value stays inside (band.js: clamped while
// dragging or typing, the track painted: hatched past it, amber near it);
// stale(on): the band shown is for another target (dimmed until a new one, and
// not clamped to: the walk stops at the wall instead).
// span(min, max): the track's ends anew (the value clamped into them).
export function slider({ label, unit, min, max, step, value = 0, onInput, onChange }) {
  const range = el('input', { type: 'range', min, max, step, value });
  const num = el('input', { type: 'number', min, max, step, value, title: unit });
  let cur = +value, wall = null, soft = 0, old = false; // the value in effect; its band, soft zone, stale
  const set = (x) => { cur = x; range.value = x; num.value = x; };
  const take = (x) => { // a value the user asked for, kept inside the wall
    const y = clamp(x, old ? null : wall);
    if (y !== x) { range.value = y; num.value = y; }
    cur = y;
    onInput(cur);
  };
  range.addEventListener('input', () => { num.value = range.value; take(+range.value); });
  range.addEventListener('change', () => onChange?.(cur));
  num.addEventListener('input', () => {
    if (num.value === '' || !Number.isFinite(+num.value)) return;
    range.value = num.value;
    take(+num.value);
  });
  num.addEventListener('change', () => { num.value = cur; onChange?.(cur); });
  const root = el('div', { class: 'row' }, el('label', { title: unit }, label), range, num);
  return { root, set, get: () => cur,
    band(b, s = 0) {
      wall = b;
      soft = s;
      old = false;
      range.classList.toggle('banded', !!b);
      range.classList.remove('stale');
      if (b) range.style.setProperty('--band-bg', background(b, min, max, soft));
      else range.style.removeProperty('--band-bg');
    },
    span(lo, hi) {
      min = lo;
      max = hi;
      for (const e of [range, num]) { e.min = lo; e.max = hi; }
      set(Math.min(hi, Math.max(lo, cur)));
      if (wall) range.style.setProperty('--band-bg', background(wall, min, max, soft));
    },
    stale(on) { old = on; range.classList.toggle('stale', on && !!wall); } };
}

export function select(label, options, value, onchange) {
  const s = el('select', { onchange: () => onchange(s.value) },
    ...options.map(([v, text]) => el('option', { value: v }, text)));
  s.value = value;
  return { root: el('label', { class: 'field' }, el('span', {}, label), s), get: () => s.value,
    // new options ([[value, text]]), keeping the chosen one if it is still there
    options(list, fallback) {
      const keep = s.value;
      s.replaceChildren(...list.map(([v, text]) => el('option', { value: v }, text)));
      s.value = list.some(([v]) => String(v) === keep) ? keep : fallback;
    },
    set: (v) => { s.value = v; }, lock: (on) => { s.disabled = on; } };
}

export function checkbox(label, checked, onchange) {
  const c = el('input', { type: 'checkbox', onchange: () => onchange?.(c.checked) });
  c.checked = checked;
  return { root: el('label', { class: 'check' }, c, label), get: () => c.checked };
}

// Apply a change without its transitions (look/components.css .settling): a
// state restored at load appears as it is instead of playing its fold. The
// style is flushed inside, so the change is already in place when the
// transitions return (frame-independent: a hidden tab draws no frames).
export function settled(apply) {
  const html = document.documentElement;
  html.classList.add('settling');
  try {
    apply();
    void html.offsetHeight;
  } finally {
    html.classList.remove('settling');
  }
}

// Open or shut a .fold region (look/components.css): it animates; shut, it is
// inert (no focus, no clicks) at once, though it stays visible while closing.
export function shut(region, closed) {
  region.classList.toggle('shut', closed);
  region.inert = closed;
}

// A collapse / expand button ('–' open, '+' folded to its title).
// onToggle(open) applies it, at once with the start state (settled: no
// animation); whether it is open is remembered in this browser under `key`
// (a convenience: it works without).
export function fold(btn, key, open, onToggle) {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(key)); } catch { /* private window */ }
  let on = typeof saved === 'boolean' ? saved : open;
  const apply = (o) => {
    on = o;
    btn.textContent = on ? '–' : '+';
    onToggle(on);
  };
  // only a choice is kept: an untouched one follows the default (a phone's, a wide window's)
  const set = (o) => {
    apply(o);
    try { localStorage.setItem(key, JSON.stringify(on)); } catch { /* private window: forget */ }
  };
  btn.addEventListener('click', () => set(!on));
  settled(() => apply(on));
  return set;
}

// Not a phone: cards start open (a phone starts with the model, cards folded).
export const wide = () => window.innerWidth > 640; // look/components.css: a phone is ≤ 640

// A light card or a dark panel (kind 'card' | 'panel': control or observe,
// look/kinds.css) that folds to its title: the '–' / '+' button in the title
// (fold), its open state kept under `key`. title: text, or nodes (a hint).
export function foldable(kind, title, key, open, ...children) {
  const toggle = el('button', { class: 'btn', title: 'collapse / expand' });
  const body = el('div', { class: 'fold' }, el('div', {}, ...children));
  const root = el('section', { class: kind }, el('h2', {}, ...[title].flat(), toggle), body);
  fold(toggle, key, open, (on) => shut(body, !on));
  return root;
}

// A status line whose tone (ok / bad / warn / '') can change. lines (1 | 2):
// a live note that keeps that many lines, empty or not, so the card does not
// change height as it changes (longer text is clipped; its title has it all).
export function note(lines = 0) {
  const base = lines ? `note keep${lines}` : 'note';
  const p = el('p', { class: base });
  return { root: p, set: (text, tone = '') => {
    p.textContent = text;
    p.className = `${base} ${tone}`;
    if (lines) p.title = text;
  } };
}
