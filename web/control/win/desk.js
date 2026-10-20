// The control page's desk: every card and panel is a window over the view
// (look/desk.css). A window is dragged by its grip (top right) or the blank
// room of its title, freely, over the others; Shift held while dragging snaps
// it to the view's edges and the other windows (dashed guides); − / + (top
// left) step its size through its
// sizes, collapsed (c: the title and its summary) first. The math is
// win/geometry.js's.
//
// Layout: until the user moves or resizes a window, the desk lays the shown
// windows out by the plan (two columns and a bottom row: geometry defaults)
// and again whenever one is shown, hidden or changes height, or the view
// changes. Once moved, the layout is the user's: each shown window kept by
// its nearest corner (its anchor), remembered in this browser with its size
// (a convenience: without storage it is this page's), and a window that grows
// keeps that corner. Reset layout forgets it. A phone (win/phone.js PHONE)
// puts them in a bottom sheet instead (win/phone.js): nothing is dragged.
import { el } from '../ui.js';
import { G, M, TOP, anchorOf, defaults, fromAnchor, keep, snap, stepped } from './geometry.js';
import { PHONE } from './phone.js';
const load = (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } };
const store = (k, v) => {
  try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, JSON.stringify(v)); } catch { /* private window */ }
};
const box = (e) => { const r = e.getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height }; };
const NO_DRAG = '.lights, button, input, select, textarea, label, a'; // a head's parts that are not its blank room
const view = () => ({ w: window.innerWidth, h: window.innerHeight });
// a remembered layout as it should be (another version's, or a hand-edited one: what is not, is dropped)
const fine = (a) => a && (a.h === 'l' || a.h === 'r') && (a.v === 't' || a.v === 'b')
  && Number.isFinite(a.x) && Number.isFinite(a.y);
function valid(s) {
  if (!s || typeof s !== 'object' || Array.isArray(s)) return null;
  const out = Object.fromEntries(Object.entries(s).filter(([, e]) => e && fine(e.a) && typeof e.s === 'string'));
  return Object.keys(out).length ? out : null;
}

// plan: {left, right, bottom: [ids] (the default columns and row, in order),
// fill: the bottom row's id that takes the room left, sizes: {id: size} the
// default sizes}; obstacles(): elements to snap to besides the windows (the
// top bar, the view cube); key: where the layout is remembered.
export function makeDesk({ plan, key = 'stewart.layout', obstacles = () => [] }) {
  const root = el('main', { class: 'desk' });
  const gv = el('div', { class: 'guide v' }), gh = el('div', { class: 'guide h' }), toast = el('div', { class: 'toast' });
  document.body.append(root, gv, gh, toast);
  const wins = new Map(); // id -> window
  const observers = []; // every window's ResizeObserver (dispose)
  let saved = valid(load(key)); // {id: {a: anchor, s: size}} | null: the plan's
  let z = 1, drag = null, queued = 0, missed = false; // missed: a layout skipped while dragging
  const phone = window.matchMedia(PHONE);
  const shown = () => [...wins.values()].filter((w) => !w.root.hidden);

  function setSize(w, s) {
    w.size = s;
    w.root.dataset.size = s;
    w.root.style.width = s === 'c' ? '' : `${w.widths[s]}px`; // collapsed: as wide as its title (CSS)
    w.sized?.(s);
    const i = w.sizes.indexOf(s);
    w.min.disabled = i === 0;
    w.max.disabled = i === w.sizes.length - 1;
  }
  function place(w, x, y) {
    const b = box(w.root);
    [x, y] = keep(x, y, b.w, b.h, view());
    w.root.style.left = `${x}px`;
    w.root.style.top = `${y}px`;
    w.anchor = anchorOf({ x, y, w: b.w, h: b.h }, view());
  }
  const reanchor = (w) => { const b = box(w.root); place(w, ...fromAnchor(w.anchor, b.w, b.h, view())); };

  // The plan's layout of what is shown; a user's layout keeps its windows and
  // puts the ones it never had where the plan would.
  // resize: sizes chosen again too (the plan's, stepped down to fit); otherwise only places
  // (a window's content changed height: re-sizing then would loop, a size step being a height change)
  function arrange(resize = false) {
    queued = 0;
    if (drag) { missed = true; return; }
    if (phone.matches) return;
    const list = shown();
    if (resize) {
      for (const w of list) {
        const s = saved?.[w.id]?.s;
        setSize(w, s && w.sizes.includes(s) ? s : (saved && w.size) || plan.sizes[w.id] || w.sizes[w.sizes.length - 1]);
      }
    }
    const top = Math.max(TOP, ...obstacles().map((o) => box(o)).filter((b) => b.y < 40).map((b) => b.y + b.h + G));
    if (resize) { fit(plan.left, top); fit(plan.right, top); }
    const m = (ids) => ids.map((id) => wins.get(id)).filter((w) => w && !w.root.hidden)
      .map((w) => ({ id: w.id, w: w.id === plan.fill && w.size !== 'c' ? w.widths[w.size] : box(w.root).w,
        h: box(w.root).h }));
    const lay = () => defaults(view(), { left: m(plan.left), right: m(plan.right), bottom: m(plan.bottom), fill: plan.fill, top });
    let at = lay();
    const f = wins.get(plan.fill);
    if (resize && f && !f.root.hidden && !saved?.[f.id] && at[f.id]?.w < f.widths[f.size]) {
      // the bottom row's last, squeezed: the largest of its sizes that fits instead
      const s = [...f.sizes].reverse().find((k) => k !== 'c' && f.widths[k] <= at[f.id].w);
      if (s) { setSize(f, s); at = lay(); }
    }
    for (const w of list) {
      const a = saved?.[w.id]?.a;
      if (a) { w.anchor = a; reanchor(w); continue; }
      const p = at[w.id] ?? { x: 120, y: 120 };
      if (p.w && !saved) w.root.style.width = `${p.w}px`; // the plan fits the bottom row's last to its room
      place(w, p.x, p.y);
    }
  }
  let resizing = false; // the queued arrange chooses sizes too
  const later = (resize = false) => {
    resizing ||= resize;
    // a task, not an animation frame: a background tab draws no frames, and its layout must still follow
    queued ||= setTimeout(() => { const r = resizing; resizing = false; arrange(r); });
  };
  // a column of the plan taller than the view: its windows the user never sized step down
  // (the lowest first) until it fits or none is above its small size
  function fit(ids, top) {
    const col = ids.map((id) => wins.get(id)).filter((w) => w && !w.root.hidden);
    const room = view().h - top - M;
    for (let n = 0; n < 12; n++) {
      if (col.reduce((a, w) => a + box(w.root).h + G, -G) <= room) return;
      const w = [...col].reverse().find((o) => !saved?.[o.id] && o.sizes.indexOf(o.size) > 1);
      if (!w) return;
      setSize(w, w.sizes[w.sizes.indexOf(w.size) - 1]);
    }
  }

  function save() {
    saved = Object.fromEntries(Object.entries(saved ?? {}).filter(([id]) => wins.has(id))); // windows that are gone: forgotten
    for (const w of shown()) saved[w.id] = { a: w.anchor, s: w.size };
    store(key, saved);
  }

  function step(w, d) {
    const i = w.sizes.indexOf(w.size), j = Math.max(0, Math.min(w.sizes.length - 1, i + d));
    if (i === j) return;
    const before = box(w.root);
    setSize(w, w.sizes[j]);
    if (phone.matches) return;
    const after = box(w.root);
    place(w, ...stepped(before, after.w, after.h, view()));
    save();
  }

  // ---- dragging: the grip only; Shift snaps (pressed or let go mid-drag too) ----
  const guide = (g, at, side) => { g.style.display = at == null ? 'none' : 'block'; if (at != null) g.style[side] = `${at}px`; };
  function move() {
    const { w, dx, dy, cx, cy, shift } = drag;
    let x = cx - dx, y = cy - dy;
    if (shift) {
      const b = box(w.root), others = [...shown().filter((o) => o !== w).map((o) => o.root), ...obstacles()].map(box);
      const s = snap({ x, y, w: b.w, h: b.h }, others, view());
      [x, y] = [s.x, s.y];
      guide(gv, s.gx, 'left');
      guide(gh, s.gy, 'top');
    } else { guide(gv, null); guide(gh, null); }
    place(w, x, y);
  }
  function grab(w, grip, e) {
    if (e.button !== 0 || phone.matches || drag) return;
    const b = box(w.root);
    drag = { w, id: e.pointerId, dx: e.clientX - b.x, dy: e.clientY - b.y, cx: e.clientX, cy: e.clientY, shift: e.shiftKey };
    try { grip.setPointerCapture(e.pointerId); } catch { /* not a live pointer (a synthetic event): moves still reach the grip */ }
    w.root.classList.add('dragging');
    hint();
  }
  function track(e) {
    if (drag?.id !== e.pointerId) return;
    Object.assign(drag, { cx: e.clientX, cy: e.clientY, shift: e.shiftKey });
    move();
  }
  function drop(e) {
    if (drag?.id !== e.pointerId) return;
    drag.w.root.classList.remove('dragging');
    guide(gv, null);
    guide(gh, null);
    drag = null;
    if (missed) { missed = false; arrange(true); } // what changed meanwhile (a window shown or hidden), placed before it is kept
    save();
  }
  const shift = (on) => (e) => { if (drag && e.key === 'Shift' && drag.shift !== on) { drag.shift = on; move(); } };
  const down = shift(true), up = shift(false);
  window.addEventListener('keydown', down);
  window.addEventListener('keyup', up);

  function hint() {
    if (load(`${key}.hinted`)) return;
    store(`${key}.hinted`, true);
    toast.textContent = 'hold Shift while dragging to snap to edges and panels';
    toast.classList.add('on');
    setTimeout(() => toast.classList.remove('on'), 2600);
  }

  // A window: id, kind ('card' control | 'panel' observe), title (text; null:
  // none), sizes (after c) and widths {size: px}; head: nodes after the name,
  // end: nodes at the title's right (mark them data-c to keep them collapsed);
  // body: the content; sized(size): its own layout per size (a chart's height).
  function add({ id, kind, title = null, nameWhenOpen = true, sizes, widths, head = [], end = [], body = [], sized = undefined }) {
    const min = el('button', { class: 'min', title: 'smaller', 'aria-label': 'smaller' }, '−');
    const max = el('button', { class: 'max', title: 'larger', 'aria-label': 'larger' }, '+');
    const name = title == null ? null : el('span', { class: 'name', ...(nameWhenOpen ? {} : { 'data-c': 'only' }) }, title);
    const grip = el('span', { class: 'grip', title: 'drag to move · hold Shift to snap' });
    const content = el('div', { class: 'body' }, ...body);
    const hd = el('div', { class: 'head' }, el('span', { class: 'lights' }, min, max), name, ...head,
      el('span', { class: 'end', 'data-c': 'also' }, ...end));
    const r = el('section', { class: `win ${kind}`, id: `win-${id}` }, hd, content, grip);
    const w = { id, root: r, body: content, sizes: ['c', ...sizes], widths, sized, min, max, size: null, anchor: null };
    wins.set(id, w);
    min.addEventListener('click', () => step(w, -1));
    max.addEventListener('click', () => step(w, 1));
    grip.addEventListener('pointerdown', (e) => grab(w, grip, e));
    // the head's blank room drags too; a drag's moves reach the window (pointer capture), so it hears them all
    hd.addEventListener('pointerdown', (e) => { if (!e.target.closest(NO_DRAG)) grab(w, hd, e); });
    r.addEventListener('pointermove', track);
    r.addEventListener('pointerup', drop);
    r.addEventListener('pointercancel', drop);
    r.addEventListener('pointerdown', () => { r.style.zIndex = ++z; }, true);
    setSize(w, plan.sizes[id] ?? w.sizes[w.sizes.length - 1]);
    root.append(r);
    // a window that changes height: the plan lays out again, a user's window keeps its corner
    const ro = new ResizeObserver(() => {
      if (phone.matches || drag || r.hidden || !w.anchor) return;
      if (saved?.[id]) reanchor(w); else later();
    });
    ro.observe(r);
    observers.push(ro);
    return {
      root: r, body: content,
      size: () => w.size,
      show(on) {
        if (r.hidden === !on) return;
        r.hidden = !on;
        if (on) r.style.zIndex = ++z;
        later(true);
      },
    };
  }

  const stack = () => { if (!phone.matches) later(true); }; // a phone's layout: win/phone.js
  phone.addEventListener('change', stack);
  const onResize = () => { if (saved) shown().forEach((w) => w.anchor && reanchor(w)); else later(true); };
  window.addEventListener('resize', onResize);
  return {
    add,
    // after every window is added: the remembered layout, else the plan's
    ready() { stack(); arrange(true); },
    reset() {
      saved = null;
      store(key, null);
      arrange(true);
    },
    // the observers and listeners go, and the desk's elements with them (the page is torn down)
    dispose() {
      for (const o of observers) o.disconnect();
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
      window.removeEventListener('resize', onResize);
      phone.removeEventListener('change', stack);
      clearTimeout(queued);
      for (const n of [root, gv, gh, toast]) n.remove();
    },
  };
}
