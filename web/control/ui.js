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

// the control's verb (12 §3 `type.action`) and widget (the row's `widget`), on the element (00-R7: the GUI half of the
// parity hook; tests/control_verbs.test.mjs reads these literals, so both are written out at the call)
export function tag(node, verb, widget) {
  node.setAttribute('data-verb', verb);
  node.setAttribute('data-widget', widget);
  return node;
}

const heading = (text) => el('h2', {}, text);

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
export function slider({ label, unit, min, max, step, value = 0, onInput, onChange = undefined }) {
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

// A status line whose tone (ok / bad / warn / '') can change. lines (1 | 2):
// a live note that keeps that many lines, empty or not, so the card does not
// change height as it changes (longer text is clipped; its title has it all) —
// except an error (tone bad), which is never clipped: it shows whole, however
// many lines it takes (user 11-30: a refusal cut to "…" told nothing).
export function note(lines = 0) {
  const base = lines ? `note keep${lines}` : 'note';
  const p = el('p', { class: base });
  return { root: p, set: (text, tone = '') => {
    p.textContent = text;
    p.className = `${tone === 'bad' ? 'note' : base} ${tone}`;
    if (lines) p.title = text;
  } };
}

// A host job's live progress (Move's planning, the vision calibration's stills): a bar and its words, hidden while none runs.
// show({value, max, text}): value null = the bar runs with no measure (a stage that says no fraction yet); show(null): hidden.
export function progressRow() {
  const bar = el('progress', { max: 1 }), words = el('span', { class: 'note' }, '');
  const root = el('div', { class: 'progress-row', role: 'status', hidden: '' }, bar, words);
  return { root, show(p) {
    root.hidden = !p;
    if (!p) return;
    bar.max = Math.max(1, p.max ?? 1);
    if (p.value == null) bar.removeAttribute('value'); else bar.value = p.value;
    put(words, p.text);
  } };
}

// A node's text, written only when it changes (every panel's repaint: no DOM churn while nothing moves).
export const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };

// Two presses within ARM_MS: the first arms (the page says so), a second of the same `what` within it sends (power.js Release, lease.js
// Take control, the calibration's restore). clock(): ms.
export const ARM_MS = 3000;
export function arming(clock = () => performance.now()) {
  let at = -Infinity, what = null;
  return {
    /** true: this press completes the two (and disarms); false: it arms `what` */
    press(w) {
      if (what === w && clock() - at < ARM_MS) { at = -Infinity; what = null; return true; }
      at = clock(); what = w;
      return false;
    },
    /** armed for `w` and still within ARM_MS */
    live: (w) => what === w && clock() - at < ARM_MS,
    /** nothing armed (a press that sent something else) */
    disarm() { at = -Infinity; what = null; },
  };
}
