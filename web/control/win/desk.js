// makeDesk is one closure that owns the state the desk writes: the windows,
// the saved layout, z, and the relayout queue (queued, missed, resizing, unclear). arrange, add, step and the observers write that queue and z,
// so they cannot leave the closure without passing the state as mutable getters and setters. The planners moved out (web/control/win/arrange.js) and the
// saved layout's persistence (web/control/win/saved.js): both are stateless and take this closure's values through a ctx.
// The control page's desk: every card and panel is a window over the view (hwc/web/look/desk.css). Dragged by its grip or title
// (web/control/win/drag.js); ⤢/⤡ toggles its two sizes (the smallest open one, the largest), × takes it off (onClose: the Components menu).
// Math: web/control/win/geometry.js; overlap rules: web/control/win/layout.js. The plan lays the shown ones out (columns and a bottom row) whenever one is
// shown, hidden or changes height, or the view changes; fit steps the unplaced ones down to fit, resolve moves the unplaced one of
// any two that overlap. A window the user moved or sized is theirs: kept by its nearest corner (its anchor), remembered in this
// browser; the others move aside for it. The fixed cards (band()) are obstacles; each column starts under the ones over its edge.
// A narrow view (web/control/win/strip.js): the instruments are tiles in a strip along the bottom edge, and the columns end above it.
import { setVar } from '../style.js';
import { el, retitle } from '../ui.js';
import { store } from 'hwc/ui/dom.js';
import { G, M, anchorOf, fromAnchor, keep, stepped } from './geometry.js';
import { clashes, hit } from './layout.js';
import { dragging } from './drag.js';
import { STRIP_MAX, stripLayout } from './strip.js';
import { PHONE } from './phone.js';
import { box, fit, giveWay, lay, placeTiles, resolve as resolveIn } from './arrange.js';
import { windowNodes } from './addopts.js';
import { loadPlan, persist, savePlan } from './saved.js';
import { layoutOf, shrinkIds, squeezeIds, stripIds } from '../window/registry.js';
import { notice } from '../notice/index.js';
import { policy } from '../policy.js';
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
  let saved = loadPlan(key); // {id: {a: anchor, s: size}} | null: the plan's (web/control/win/saved.js)
  let only = /** @type {((id: string) => boolean) | null} */ (null), before = /** @type {Map<string, string> | null} */ (null); // `keep`: which windows have the desk to themselves, and every window's size before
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
    if (!strip())
      return v;
    const s = stripLayout(v, tiles().map((w) => ({ id: w.id, open: w.size !== 'c', // a collapsed tile's size is measured when it was collapsed
      w: w.size === 'c' ? w.cw ?? 260 : box(w.root).w, h: w.size === 'c' ? w.ch ?? 40 : box(w.root).h })));
    return { ...v, bottom: s.top - G, strip: s };
  };
  const fixed = () => view().fixed.map((b) => ({ id: '#fixed', ...b, saved: true })); // the console: it never moves
  // what the planners (web/control/win/arrange.js) read and write through: this closure's values, by function
  const ctx = { wins, shown, cur, view, tiles, saved: () => saved, fixed, setSize, place, save };
  const bandRO = new ResizeObserver(() => later(true)); // the bar wraps, a chip or the paused badge shows: the top moves
  const dragger = dragging({ gv, gh, shown, obstacles, view, place, save, can: (w) => !phone.matches && !(strip() && isTile(w)),
    rearrange: () => {
      if (missed) {
      missed = false;
      arrange(true);
    } else
      resolveIn(ctx);
    }, // what changed meanwhile (a window shown or hidden); else the plan's that the drop covers move aside
    hint: () => {
      if (store.get(`${key}.hinted`))
      return;
      persist(`${key}.hinted`, true);
      say('hold Shift while dragging to snap to edges and panels');
    } });

  function setSize(w, s) {
    w.size = s;
    w.root.dataset.size = s;
    setVar(w.root, '--win-w', s === 'c' ? '' : `${w.widths[s]}px`); // collapsed: as wide as its title (CSS)
    w.sized?.(s);
    const big = s === w.sizes[w.sizes.length - 1]; // two sizes a person picks: the smallest open one and the largest (the desk may fold to 'c')
    w.grow.hidden = s !== 'c' && w.sizes.length <= 2; // one open size: nothing to pick, but a folded window can always be opened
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
  const reanchor = (w) => {
    const b = box(w.root);
    place(w, ...fromAnchor(w.anchor, b.w, b.h, view()));
  };

  // The plan's layout of what is shown; a user's layout keeps its windows and
  // puts the ones it never had where the plan would.
  // resize: sizes chosen again too (the plan's, stepped down to fit); otherwise only places
  // (a window's content changed height: re-sizing then would loop, a size step being a height change)
  // -> whether the layout is clear now (false: the plan could not clear what it shows, e.g. a tile grown with no room)
  // resize: each shown window takes the size it had, else its plan's, else its largest; a strip's tiles start collapsed
  function sizeShown(list) {
    for (const w of list) {
      const s = saved?.[w.id]?.s;
      setSize(w, s && w.sizes.includes(s) ? s : (saved && w.size) || layoutOf(w.id)?.size || w.sizes[w.sizes.length - 1]);
    }
    if (strip())
      for (const t of tiles())
      setSize(t, 'c');
  }
  // the bottom row's last, squeezed: the largest of its sizes that fits instead (re-laid out only when it changed)
  function fitBottomRowLast(c, top, at, resize) {
    const f = wins.get(c.fill);
    if (!(resize && f && !f.root.hidden && !saved?.[f.id] && at[f.id]?.w < f.widths[f.size]))
      return at;
    const s = [...f.sizes].reverse().find((k) => k !== 'c' && f.widths[k] <= at[f.id].w);
    if (!s)
      return at;
    setSize(f, s);
    return lay(ctx, top);
  }
  // a window whose body scrolls, given less than its height by its column (geometry.js stack)
  function squeezeScroll(at) {
    for (const id of squeezeIds()) {
      const w = wins.get(id), h = at[id]?.h, sq = !!h && !saved?.[id];
      if (!w)
        continue;
      setVar(w.root, '--win-max-h', sq ? `${h}px` : '');
      setVar(w.body, '--body-min-h', sq ? '0' : '');
      setVar(w.body, '--body-oy', sq ? 'auto' : '');
    }
  }
  // a user's anchored window keeps its corner; the others go where the plan put them
  function placeShown(list, at) {
    for (const w of list) {
      const a = saved?.[w.id]?.a;
      if (a) {
        w.anchor = a;
        reanchor(w);
        continue;
      }
      const p = at[w.id] ?? { x: 120, y: 120 };
      if (p.w && !saved?.[w.id])
        setVar(w.root, '--win-w', `${p.w}px`); // the plan fits the bottom row's last to its room
      place(w, p.x, p.y);
    }
  }
  // on the page: shown by its panel, and not standing aside for those that have the desk to themselves
  const paint = (w) => {
    w.root.hidden = w.off || (only !== null && !only(w.id));
  };
  function arrange(resize = false) {
    queued = 0;
    if (dragger.busy()) {
      missed = true;
      return true;
    }
    if (phone.matches)
      return true;
    const list = shown();
    if (resize)
      sizeShown(list);
    if (strip())
      for (const t of tiles())
      if (t.size === 'c') {
      const b = box(t.root);
      t.cw = b.w;
      t.ch = b.h;
    }
    const v = view(), top = v.top, c = cur();
    fit(ctx, top, resize); // only shrinks (and minimises on a resize, arrange.js), so a layout that changed height settles (no loop)
    const at = fitBottomRowLast(c, top, lay(ctx, top), resize);
    squeezeScroll(at);
    placeShown(list, at);
    if (strip())
      placeTiles(ctx, v);
    giveWay(ctx);
    resolveIn(ctx);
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
      if (unclear && unclear <= 4)
        later(true);
    }, unclear ? policy.desk.relayout : policy.desk.coalesce);
  };

  // the user's windows (web/control/win/saved.js savePlan): the one just moved or sized (id) and those already theirs keep their anchor and size
  function save(id = null) {
    if (id !== null) {
      const w = wins.get(id), at = box(w.root);
      w.over = new Set(shown().filter((o) => o !== w && hit(at, box(o.root))).map((o) => o.id)); // laid over them by hand: that stands
    }
    saved = savePlan(key, saved, wins, shown(), id);
  }

  // a size step; a grow the desk cannot clear is reverted, and says so
  function step(w, d) {
    const i = w.sizes.indexOf(w.size), j = Math.max(0, Math.min(w.sizes.length - 1, i + d));
    if (i === j)
      return;
    if (strip() && isTile(w)) { // a tile expands above the strip if the columns can end above it, else it says so
      const was = w.size, sizes = shown().map((x) => [x, x.size]); // a refused grow leaves every window as it was (the fit may have stepped some down)
      setSize(w, w.sizes[j]);
      if (d > 0 && !arrange()) {
        setSize(w, was);
        for (const [x, s] of sizes)
        setSize(x, s);
        arrange();
        say(`no room: ${w.title}`);
      }
      else if (d < 0)
        arrange();
      return;
    }
    const before = box(w.root), anchor = w.anchor, was = w.size;
    setSize(w, w.sizes[j]);
    if (phone.matches)
      return;
    const after = box(w.root);
    place(w, ...stepped(before, after.w, after.h, view()));
    if (d > 0 && !resolveIn(ctx, w.id)) {
      setSize(w, was);
      place(w, before.x, before.y);
      w.anchor = anchor;
      say(`no room: ${w.title}`);
      return;
    }
    save(w.id);
  }

  // a window raised over the others; the plan's safety windows over every other one (nothing covers their controls)
  const lift = (w) => {
    z = z >= 900 ? 1 : z + 1;
    setVar(w.root, '--win-z', (layoutOf(w.id)?.safety ? 1000 : 0) + z);
  };

  // A window: id, kind ('card' control | 'panel' observe), title (text; null:
  // none), sizes (after c) and widths {size: px}; head: nodes after the name,
  // end: nodes at the title's right (mark them data-c to keep them collapsed);
  // body: the content; sized(size): its own layout per size (a chart's height).
  function add({ id, kind, title = null, nameWhenOpen = true, sizes, widths, head = [], end = [], body = [], sized = undefined, onClose = null }) {
    const w = windowNodes({ id, kind, title, nameWhenOpen, sizes, widths, head, end, body, sized, onClose }, { step });
    const { root: r, head: hd, grip } = w;
    wins.set(id, w);
    w.off = r.hidden; // its panel, or the person, has it off the desk
    paint(w);
    grip.addEventListener('pointerdown', (e) => dragger.grab(w, grip, e));
    // the head's blank room drags too; a drag's moves reach the window (pointer capture), so it hears them all
    hd.addEventListener('pointerdown', (e) => {
      if (!/** @type {Element} */ (e.target).closest(NO_DRAG))
      dragger.grab(w, hd, e);
    });
    r.addEventListener('pointermove', dragger.track);
    r.addEventListener('pointerup', dragger.drop);
    r.addEventListener('pointercancel', dragger.drop);
    r.addEventListener('pointerdown', () => lift(w), true);
    if (layoutOf(id)?.safety)
      setVar(r, '--win-z', 1000);
    setSize(w, layoutOf(id)?.size ?? w.sizes[w.sizes.length - 1]);
    root.append(r);
    // a window that changes height: the plan lays out again; a user's window keeps its corner, and what it then covers gives way (a strip tile: the strip does)
    const ro = new ResizeObserver(() => {
      if (phone.matches || dragger.busy() || r.hidden)
        return;
      if (saved?.[id] && w.anchor && !(strip() && isTile(w))) {
        reanchor(w);
        giveWay(ctx);
        resolveIn(ctx);
      } else
        later();
    });
    ro.observe(r);
    observers.push(ro);
    return {
      root: r, body: w.body,
      size: () => w.size,
      show(on) {
        if (w.off === !on)
          return;
        w.off = !on;
        paint(w);
        if (on)
          lift(w);
        arrange(true); // placed now: a window shown is never seen where it was not yet laid out (a queued layout can wait)
      },
      /** its content in sight: unfolded, and over the others */
      open() {
        if (w.size === 'c')
          step(w, 1);
        lift(w);
      },
    };
  }

  const stack = () => {
    if (!phone.matches)
    later(true);
  }; // a phone's layout: web/control/win/phone.js
  phone.addEventListener('change', stack);
  const onNarrow = () => later(true); // the strip comes or goes: the layout is laid again
  narrow.addEventListener('change', onNarrow);
  let disposed = false; // the page is torn down: a late font load does not lay the desk out again
  const onResize = () => {
    if (saved)
    shown().forEach((w) => w.anchor && reanchor(w));
    if (!saved || strip())
    later(true);
  };
  window.addEventListener('resize', onResize);
  return {
    add,
    // the first pass; and once the fonts are in (the windows' heights settle), another
    ready() {
      stack();
      arrange(true);
      band().forEach((e) => e && bandRO.observe(e));
      document.fonts?.ready.then(() => {
      if (!disposed)
      later(true);
    });
    },
    reset() {
      saved = null;
      persist(key, null);
      arrange(true);
    }, // what is shown, packed to the edges (the user's places forgotten)
    /** The desk is only for the windows `keep` names, laid out as if there were no others (each as the person sized it, else at its plan's size);
     *  null: every window is back at the size it had. */
    only(keep) {
      if (keep === null && only === null)
        return;
      const first = keep !== null && before === null;
      only = keep;
      if (first)
        before = new Map([...wins.values()].map((w) => [w.id, w.size]));
      for (const w of wins.values()) {
        paint(w);
        const s = keep === null ? before?.get(w.id) : first && !w.root.hidden && !saved?.[w.id] ? layoutOf(w.id)?.size : null;
        if (s)
          setSize(w, s);
      }
      if (keep === null)
        before = null;
      arrange(true);
    },
    // the observers and listeners go, and the desk's elements with them (the page is torn down)
    dispose() {
      for (const o of [...observers, bandRO])
        o.disconnect();
      dragger.dispose();
      window.removeEventListener('resize', onResize);
      phone.removeEventListener('change', stack);
      narrow.removeEventListener('change', onNarrow);
      disposed = true;
      policy.clear(queued);
      for (const n of [root, gv, gh, toast.root])
        n.remove();
    },
  };
}
