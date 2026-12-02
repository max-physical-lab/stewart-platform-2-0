// Size: 305 lines, over the 150 target (Phase 9 checked, kept whole): makeDesk is one closure: the windows, the saved layout, the strip view and
// z are read by the layout solver (arrange, fit, resolve), the gestures (step, add) and the persistence (save); a split passes them as parameters.
// The control page's desk: every card and panel is a window over the view (hwc/web/look/desk.css). Dragged by its grip or title
// (web/control/win/drag.js); ⤢/⤡ toggles its two sizes (the smallest open one, the largest), × takes it off (onClose: the Components menu).
// Math: web/control/win/geometry.js; overlap rules: web/control/win/layout.js. The plan lays the shown ones out (columns and a bottom row) whenever one is
// shown, hidden or changes height, or the view changes; fit steps the unplaced ones down to fit, resolve moves the unplaced one of
// any two that overlap. A window the user moved or sized is theirs: kept by its nearest corner (its anchor), remembered in this
// browser; the others move aside for it. The fixed cards (band()) are obstacles; each column starts under the ones over its edge.
// A narrow view (web/control/win/strip.js): the instruments are tiles in a strip along the bottom edge, and the columns end above it.
import { setVar } from '../style.js';
import { button, el, retitle } from '../ui.js';
import { store } from 'hwc/ui/dom.js';
import { G, M, anchorOf, defaults, fromAnchor, keep, stepped } from './geometry.js';
import { clashes, clear, valid } from './layout.js';
import { dragging } from './drag.js';
import { STRIP_MAX, stripLayout } from './strip.js';
import { PHONE } from './phone.js';
import { layoutOf, shrinkIds, squeezeIds, stripIds } from '../window/registry.js';
import { notice } from '../notice/index.js';
import { policy } from '../policy.js';
// a null value removes the key (the default layout comes back)
const persist = (k, v) => (v == null ? store.remove(k) : store.set(k, v));
const box = (e) => { const r = e.getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height }; };
const NO_DRAG = '.lights, button, input, select, textarea, label, a'; // a head's parts that are not its blank room

// plan: {left, right, bottom: [ids] (the default columns and row, in order),
// fill: the bottom row's id that takes the room left, narrow: the narrow view's
// columns (web/control/plan.js). Each window's size, min, shrink, squeeze, safety and strip
// are its layout (web/control/window/registry.js); obstacles():
// elements to snap to besides the windows (the top bar, the view cube); band():
// the elements that hang under the top bar (the view's top is under them); key:
// where the layout is remembered.
export function makeDesk({ plan, key = 'stewart.layout', obstacles = () => [], band = () => [] }) {
  const root = el('main', { class: 'desk' });
  const gv = el('div', { class: 'guide v' }), gh = el('div', { class: 'guide h' });
  const toast = notice({ level: 'polite', className: 'toast', shownClass: 'on', keepText: true }); // a desk message (form 4): polite, TOAST long
  document.body.append(root, gv, gh, toast.root);
  const wins = new Map(); // id -> window
  const observers = []; // every window's ResizeObserver (dispose)
  let saved = valid(store.get(key)); // {id: {a: anchor, s: size}} | null: the plan's
  let z = 1, queued = 0, missed = false; // missed: a layout skipped while dragging
  const phone = window.matchMedia(PHONE);
  const narrow = window.matchMedia(`(max-width: ${STRIP_MAX - 1}px)`);
  const strip = () => narrow.matches && !phone.matches; // the instrument strip is this view's
  const isTile = (w) => layoutOf(w.id)?.strip != null;
  // the plan as this view lays it out: its columns (the narrow view's), the shrink list and each window's smallest size there
  const cur = () => (strip() ? { ...plan, ...plan.narrow, shrink: shrinkIds(true), min: (id) => layoutOf(id)?.narrow?.min }
    : { ...plan, shrink: shrinkIds(false), min: (id) => layoutOf(id)?.min });
  const tiles = () => stripIds().map((id) => wins.get(id)).filter((w) => w && !w.root.hidden);
  const shown = () => [...wins.values()].filter((w) => !w.root.hidden && !(strip() && isTile(w))); // the columns and Now
  const say = (text) => toast.show(text, { ms: policy.notice.toast });
  // the view: band() (the console, top right) is fixed, no window laid over it; the right column under it (rtop); a strip view: above the strip
  const view = () => {
    const bs = band().filter(Boolean).map(box).filter((b) => b.h > 0), W = window.innerWidth;
    const under = (f) => Math.max(M, ...bs.filter(f).map((b) => b.y + b.h + G)); // a column starts under what is fixed over its edge
    const v = { w: W, h: window.innerHeight, top: under((b) => b.x < 100), rtop: under((b) => b.x + b.w > W - 100), fixed: bs };
    if (!strip()) return v;
    const s = stripLayout(v, tiles().map((w) => ({ id: w.id, open: w.size !== 'c', // a collapsed tile's size is measured when it was collapsed
      w: w.size === 'c' ? w.cw ?? 260 : box(w.root).w, h: w.size === 'c' ? w.ch ?? 40 : box(w.root).h })));
    return { ...v, bottom: s.top - G, strip: s };
  };
  const fixed = () => view().fixed.map((b) => ({ id: '#fixed', ...b, saved: true })); // the console: it never moves
  const bandRO = new ResizeObserver(() => later(true)); // the bar wraps, a chip or the paused badge shows: the top moves
  const dragger = dragging({ gv, gh, shown, obstacles, view, place, save, can: (w) => !phone.matches && !(strip() && isTile(w)),
    rearrange: () => { if (missed) { missed = false; arrange(true); } else resolve(); }, // what changed meanwhile (a window shown or hidden); else the plan's that the drop covers move aside
    hint: () => { if (store.get(`${key}.hinted`)) return; persist(`${key}.hinted`, true); say('hold Shift while dragging to snap to edges and panels'); } });

  function setSize(w, s) {
    w.size = s;
    w.root.dataset.size = s;
    setVar(w.root, '--win-w', s === 'c' ? '' : `${w.widths[s]}px`); // collapsed: as wide as its title (CSS)
    w.sized?.(s);
    const big = s === w.sizes[w.sizes.length - 1]; // two sizes a person picks: the smallest open one and the largest (the desk may fold to 'c')
    w.grow.hidden = w.sizes.length <= 2;
    w.grow.textContent = big ? '⤡' : '⤢';
    retitle(w.grow, big ? 'smaller' : 'larger');
    w.grow.setAttribute('aria-label', big ? 'smaller' : 'larger');
  }
  function place(w, x, y) {
    const b = box(w.root);
    [x, y] = keep(x, y, b.w, b.h, view());
    setVar(w.root, '--win-x', `${x}px`);
    setVar(w.root, '--win-y', `${y}px`);
    w.anchor = anchorOf({ x, y, w: b.w, h: b.h }, view());
  }
  const reanchor = (w) => { const b = box(w.root); place(w, ...fromAnchor(w.anchor, b.w, b.h, view())); };
  // a strip tile: where the strip puts it (direct: keep() bounds the columns, not the strip below them)
  const putTile = (w, x, y) => { setVar(w.root, '--win-x', `${x}px`); setVar(w.root, '--win-y', `${y}px`); };

  // the plan's default layout of the shown windows at their current sizes (a fill window's width the layout set)
  // (a shown window the plan does not list joins an edge column too: a card the left, a panel the right; nothing floats mid-view)
  function lay(top) {
    const c = cur(), m = (ids) => ids.map((id) => wins.get(id)).filter((w) => w && !w.root.hidden)
      .map((w) => ({ id: w.id, w: w.id === c.fill && w.size !== 'c' ? w.widths[w.size] : box(w.root).w, h: tall(w), min: layoutOf(w.id)?.squeeze }));
    const listed = new Set([...c.left, ...c.right, ...c.bottom]), rest = (k) => shown().filter((w) => !listed.has(w.id) && w.kind === k).map((w) => w.id);
    return defaults(view(), { left: m([...c.left, ...rest('card')]), right: m([...c.right, ...rest('panel')]), bottom: m(c.bottom), fill: c.fill, top });
  }
  // a window's own height: a squeezed one's too (its body scrolls: what it would be given room)
  const tall = (w) => { const h = box(w.root).h; return w.root.style.maxHeight ? h - w.body.clientHeight + w.body.scrollHeight : h; };
  // the boxes the shown windows get: a saved one where its anchor puts it, else where the plan has it
  function boxesOf(at) {
    return shown().map((w) => {
      const b = box(w.root), a = saved?.[w.id]?.a, p = at[w.id];
      const [x, y] = a ? fromAnchor(a, b.w, b.h, view()) : [p?.x ?? 120, p?.y ?? 120];
      return { id: w.id, x, y, w: a ? b.w : (p?.w ?? b.w), h: a ? b.h : (p?.h ?? tall(w)), saved: !!a };
    });
  }

  // a window's smallest size the desk fits it to: its plan min, else 'c' for the shrink list, else its summary 's'
  const floor = (w) => { const m = cur().min(w.id); return Math.max(1, m ? w.sizes.indexOf(m) : 1); }; // never folded to 'c': two sizes only
  // the next window to step down: the shrink list first, then the columns from the bottom up; only the unsaved (the user's sizes stand)
  function shrinkable() {
    const c = cur();
    for (const id of [...c.shrink, ...[...c.left, ...c.right].reverse()]) {
      const w = wins.get(id);
      if (w && !w.root.hidden && !saved?.[id] && w.sizes.indexOf(w.size) > floor(w)) return w;
    }
    return null;
  }
  // the plan does not fit the view (a column too tall, two windows over each other): unsaved windows step down, one size at a time,
  // until it fits or none can
  function fit(top) {
    for (let n = 0; n < 40 && clashes([...boxesOf(lay(top)), ...fixed()], view()); n++) {
      const w = shrinkable();
      if (!w) return;
      setSize(w, w.sizes[w.sizes.indexOf(w.size) - 1]);
    }
  }
  // clears the overlaps (layout.js clear) and saves; pref (a window the user grew) with no clear place: false, nothing moves
  function resolve(pref = null) {
    const list = [...shown().map((w) => ({ id: w.id, ...box(w.root), saved: !!saved?.[w.id] })), ...fixed()];
    const { moves, failed } = clear(list, view(), pref);
    if (failed) return false;
    for (const m of moves) place(wins.get(m.id), m.x, m.y);
    if (moves.length) save();
    return true;
  }

  // the strip: each tile where the strip has it (an expanded one, a row above the collapsed)
  function placeTiles(v) {
    for (const t of tiles()) putTile(t, v.strip.at[t.id].x, v.strip.at[t.id].y);
  }
  // The plan's layout of what is shown; a user's layout keeps its windows and
  // puts the ones it never had where the plan would.
  // resize: sizes chosen again too (the plan's, stepped down to fit); otherwise only places
  // (a window's content changed height: re-sizing then would loop, a size step being a height change)
  // -> whether the layout is clear now (false: the plan could not clear what it shows, e.g. a tile grown with no room)
  function arrange(resize = false) {
    queued = 0;
    if (dragger.busy()) { missed = true; return true; }
    if (phone.matches) return true;
    const list = shown();
    if (resize) {
      for (const w of list) {
        const s = saved?.[w.id]?.s;
        setSize(w, s && w.sizes.includes(s) ? s : (saved && w.size) || layoutOf(w.id)?.size || w.sizes[w.sizes.length - 1]);
      }
      if (strip()) for (const t of tiles()) setSize(t, 'c'); // the strip's tiles start collapsed
    }
    if (strip()) for (const t of tiles()) if (t.size === 'c') { const b = box(t.root); t.cw = b.w; t.ch = b.h; }
    const v = view(), top = v.top, c = cur();
    fit(top); // only shrinks, so a layout that changed height settles (no loop)
    let at = lay(top);
    const f = wins.get(c.fill);
    if (resize && f && !f.root.hidden && !saved?.[f.id] && at[f.id]?.w < f.widths[f.size]) {
      // the bottom row's last, squeezed: the largest of its sizes that fits instead
      const s = [...f.sizes].reverse().find((k) => k !== 'c' && f.widths[k] <= at[f.id].w);
      if (s) { setSize(f, s); at = lay(top); }
    }
    for (const id of squeezeIds()) { // a window whose body scrolls, given less than its height by its column (geometry.js stack)
      const w = wins.get(id), h = at[id]?.h, sq = !!h && !saved?.[id];
      if (!w) continue;
      setVar(w.root, '--win-max-h', sq ? `${h}px` : ''); setVar(w.body, '--body-min-h', sq ? '0' : ''); setVar(w.body, '--body-oy', sq ? 'auto' : '');
    }
    for (const w of list) {
      const a = saved?.[w.id]?.a;
      if (a) { w.anchor = a; reanchor(w); continue; }
      const p = at[w.id] ?? { x: 120, y: 120 };
      if (p.w && !saved?.[w.id]) setVar(w.root, '--win-w', `${p.w}px`); // the plan fits the bottom row's last to its room
      place(w, p.x, p.y);
    }
    if (strip()) placeTiles(v);
    resolve();
    return !clashes([...shown().map((w) => ({ id: w.id, ...box(w.root) })), ...fixed()], view());
  }
  let resizing = false; // the queued arrange chooses sizes too
  let unclear = 0; // queued arrangements in a row that left the windows as they are measured to clash (a late relayout)
  const later = (resize = false) => {
    resizing ||= resize;
    // a task, not an animation frame: a background tab draws no frames, and its layout must still follow
    queued ||= policy.after(() => {
      const r = resizing;
      resizing = false;
      // the windows as the DOM now measures them: a clash left (heights that settled after the plan was made) lays out again, a few times
      unclear = arrange(r) ? 0 : unclear + 1;
      if (unclear && unclear <= 4) later(true);
    }, unclear ? policy.desk.relayout : policy.desk.coalesce);
  };

  // the user's windows: the one just moved or sized (id) and those already theirs (their anchor and size follow);
  // the plan's others stay the plan's. Gone windows are forgotten; none left: the plan's again (null)
  function save(id = null) {
    const next = Object.fromEntries(Object.entries(saved ?? {}).filter(([k]) => wins.has(k)));
    for (const w of shown()) if (w.id === id || next[w.id]) next[w.id] = { a: w.anchor, s: w.size };
    saved = Object.keys(next).length ? next : null;
    persist(key, saved);
  }

  // a size step; a grow the desk cannot clear is reverted, and says so
  function step(w, d) {
    const i = w.sizes.indexOf(w.size), j = Math.max(0, Math.min(w.sizes.length - 1, i + d));
    if (i === j) return;
    if (strip() && isTile(w)) { // a tile expands above the strip if the columns can end above it, else it says so
      const was = w.size, sizes = shown().map((x) => [x, x.size]); // a refused grow leaves every window as it was (the fit may have stepped some down)
      setSize(w, w.sizes[j]);
      if (d > 0 && !arrange()) { setSize(w, was); for (const [x, s] of sizes) setSize(x, s); arrange(); say(`no room: ${w.title}`); }
      else if (d < 0) arrange();
      return;
    }
    const before = box(w.root), anchor = w.anchor, was = w.size;
    setSize(w, w.sizes[j]);
    if (phone.matches) return;
    const after = box(w.root);
    place(w, ...stepped(before, after.w, after.h, view()));
    if (d > 0 && !resolve(w.id)) {
      setSize(w, was);
      place(w, before.x, before.y);
      w.anchor = anchor;
      say(`no room: ${w.title}`);
      return;
    }
    save(w.id);
  }

  // a window raised over the others; the plan's safety windows over every other one (nothing covers their controls)
  const lift = (w) => { z = z >= 900 ? 1 : z + 1; setVar(w.root, '--win-z', (layoutOf(w.id)?.safety ? 1000 : 0) + z); };

  // A window: id, kind ('card' control | 'panel' observe), title (text; null:
  // none), sizes (after c) and widths {size: px}; head: nodes after the name,
  // end: nodes at the title's right (mark them data-c to keep them collapsed);
  // body: the content; sized(size): its own layout per size (a chart's height).
  function add({ id, kind, title = null, nameWhenOpen = true, sizes, widths, head = [], end = [], body = [], sized = undefined, onClose = null }) {
    // the size: the smallest open one ⇄ the largest (its click steps it, below)
    const grow = button('⤢', () => { const i = w.sizes.indexOf(w.size), top = w.sizes.length - 1; step(w, i === top ? 1 - i : top - i); },
      { attrs: { class: 'grow' } }); // its title and name are setSize's (every window gets one at add)
    const close = button('×', () => onClose?.(), { title: 'take it off the desk (Components puts it back)', attrs: { class: 'close', 'aria-label': 'close' } });
    close.hidden = !onClose;
    const name = title == null ? null : el('span', { class: 'name', ...(nameWhenOpen ? {} : { 'data-c': 'only' }) }, title);
    const grip = el('span', { class: 'grip', title: 'drag to move · hold Shift to snap' });
    const content = el('div', { class: 'body' }, ...body);
    const hd = el('div', { class: 'head' }, el('span', { class: 'lights' }, close, grow), name, ...head,
      el('span', { class: 'end', 'data-c': 'also' }, ...end));
    const r = el('section', { class: `win ${kind}`, id: `win-${id}` }, hd, content, grip);
    const w = { id, kind, title: title ?? id, root: r, body: content, sizes: ['c', ...sizes], widths, sized, grow, close, size: null, anchor: null };
    wins.set(id, w);
    grip.addEventListener('pointerdown', (e) => dragger.grab(w, grip, e));
    // the head's blank room drags too; a drag's moves reach the window (pointer capture), so it hears them all
    hd.addEventListener('pointerdown', (e) => { if (!/** @type {Element} */ (e.target).closest(NO_DRAG)) dragger.grab(w, hd, e); });
    r.addEventListener('pointermove', dragger.track);
    r.addEventListener('pointerup', dragger.drop);
    r.addEventListener('pointercancel', dragger.drop);
    r.addEventListener('pointerdown', () => lift(w), true);
    if (layoutOf(id)?.safety) setVar(r, '--win-z', 1000);
    setSize(w, layoutOf(id)?.size ?? w.sizes[w.sizes.length - 1]);
    root.append(r);
    // a window that changes height: the plan lays out again, a user's window keeps its corner (a strip tile: the strip does)
    const ro = new ResizeObserver(() => {
      if (phone.matches || dragger.busy() || r.hidden) return;
      if (saved?.[id] && w.anchor && !(strip() && isTile(w))) reanchor(w); else later();
    });
    ro.observe(r);
    observers.push(ro);
    return {
      root: r, body: content,
      size: () => w.size,
      show(on) {
        if (r.hidden === !on) return;
        r.hidden = !on;
        if (on) lift(w);
        arrange(true); // placed now: a window shown is never seen where it was not yet laid out (a queued layout can wait)
      },
    };
  }

  const stack = () => { if (!phone.matches) later(true); }; // a phone's layout: web/control/win/phone.js
  phone.addEventListener('change', stack);
  narrow.addEventListener('change', () => later(true)); // the strip comes or goes: the layout is laid again
  const onResize = () => { if (saved) shown().forEach((w) => w.anchor && reanchor(w)); if (!saved || strip()) later(true); };
  window.addEventListener('resize', onResize);
  return {
    add,
    // the first pass; and once the fonts are in (the windows' heights settle), another
    ready() { stack(); arrange(true); band().forEach((e) => e && bandRO.observe(e)); document.fonts?.ready.then(() => later(true)); },
    reset() { saved = null; persist(key, null); arrange(true); }, // what is shown, packed to the edges (the user's places forgotten)
    // the observers and listeners go, and the desk's elements with them (the page is torn down)
    dispose() {
      for (const o of [...observers, bandRO]) o.disconnect();
      dragger.dispose();
      window.removeEventListener('resize', onResize);
      phone.removeEventListener('change', stack);
      policy.clear(queued);
      for (const n of [root, gv, gh, toast.root]) n.remove();
    },
  };
}
