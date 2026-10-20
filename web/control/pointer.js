// The one owner of a press on the 3D view. Every handler that wants the canvas — the plate drag (drag.js), the hands
// (disturb/gesture.js), the slingshot (disturb/sling.js) — registers here as an owner of one tool and nothing else
// listens on the canvas. Two tools, one always on: Move (the pose handles: the plate drag) and Disturb (the force
// targets: plate, rim, ball, table). A press picks exactly ONE owner — the tool's, by priority; only its session gets
// the moves and the release; a press nobody claims is the orbit's (OrbitControls hears it natively) and, if it did not
// travel, a tap (pick.js). While a session lives the orbit is off, the tool cannot change, and Escape cancels it.
// Keys: M / D pick the tool (hold one to borrow it until released); the default follows the mode and the power
// (Move where the plate can be dragged, else Disturb). A pick the user made stays through a mode or power change;
// it falls back only while its tool cannot be used (Move, when the plate cannot be dragged). Escape cancels the
// press and the onCancel hooks (move.js's pending Go), unless a listener already handled it (defaultPrevented).
//
// owner: {name, tool: 'move' | 'disturb', prio, claim(e) -> session | null, hover?(e) -> cursor | null, leave?()}
// session: {move(e), up(e) -> 'tap' when the press was only a click, cancel(), second?(e) -> true when it is over}; up and cancel end it
// why() -> the reason Move cannot be used (null: no reason given); say(text) shows a reason the user asked for (a key).
const TAP = 5; // px a press may travel and still be a tap
const HOLD_MS = 350; // a key held this long is borrowed, not chosen
const HOVER_MS = 50;

export function makeRouter(canvas, { controls = null, canMove = /** @type {() => boolean} */ (() => true),
  why = /** @type {() => string | null} */ (() => null), say = /** @type {(text: string) => void} */ (() => {}) } = {}) {
  const owners = [], taps = new Set(), subs = new Set(), cancels = new Set();
  let user = null, auto = canMove() ? 'move' : 'disturb', shown = null, active = null, down = null;
  let borrowed = null, lastHover = 0, over = null; // borrowed: {key, back, t0}; over: the owner whose hover is on
  const reason = () => (canMove() ? null : (why() ?? 'Move is not available here'));

  const tool = () => user ?? auto;
  function emit() {
    const t = tool(), key = `${t}|${canMove()}|${reason()}`;
    if (key === shown) return;
    shown = key;
    canvas.dataset.tool = t;
    for (const f of subs) f(t, canMove());
  }
  function sync() { // the mode or the power moved: the default follows; the user's pick stays unless it cannot be used now
    if (active) return; // (finish() syncs when it ends)
    auto = canMove() ? 'move' : 'disturb';
    if (user === 'move' && !canMove()) user = null;
    emit();
  }
  function use(t) { // {ok, reason}: not now (a press is live; Move where the plate cannot be dragged)
    if (active) return { ok: false, reason: 'finish the press first' };
    if (t === 'move' && !canMove()) return { ok: false, reason: reason() };
    user = t;
    leaveHover();
    emit();
    return { ok: true, reason: null };
  }
  function leaveHover() {
    if (over) { over.leave?.(); over = null; }
    delete canvas.dataset.cur;
  }
  function finish() {
    active = null;
    if (controls) controls.enabled = true;
    if (borrowed?.done) { const b = borrowed; borrowed = null; use(b.back); }
    sync();
  }
  function cancel() {
    if (!active) return;
    const s = active.session;
    finish();
    s.cancel();
  }
  // the window lost the keyboard or the pointer (alt-tab, a dialog): no release or key-up will come
  function lost() {
    cancel();
    if (borrowed) { const b = borrowed; borrowed = null; if (performance.now() - b.t0 >= HOLD_MS) use(b.back); } // a held key goes back
    down = null;
  }

  const host = canvas.parentElement;
  // the press is the owner's: the orbit is off (controls), the rest of the page still hears it (a popover closes on
  // a press elsewhere); without controls to switch off, nothing else may see it
  const block = (e) => { e.preventDefault(); if (!controls) e.stopPropagation(); };
  host.addEventListener('contextmenu', (e) => { if (active) e.preventDefault(); }, true);
  window.addEventListener('blur', lost);
  document.addEventListener('visibilitychange', () => { if (document.hidden) lost(); });
  host.addEventListener('pointerdown', (e) => { // capture: before the orbit controls
    if (e.target !== canvas) return;
    if (!e.isPrimary) { // a second finger: the owner's (hold, cancel) or the pinch's
      down = null;
      if (active) { if (active.session.second?.(e)) finish(); block(e); }
      return;
    }
    if (e.button !== 0) return; // another button mid-press is not a press (and does not end one)
    cancel(); // a release that never came
    sync();
    leaveHover();
    const t = tool();
    for (const o of owners) {
      if (o.tool !== t) continue;
      const session = o.claim(e);
      if (!session) continue;
      active = { owner: o, session, id: e.pointerId };
      if (controls) controls.enabled = false; // before the orbit hears the press: the one thing stopped
      block(e);
      return;
    }
    down = { x: e.clientX, y: e.clientY, id: e.pointerId }; // nobody's: the orbit's, and perhaps a tap
  }, true);

  window.addEventListener('pointermove', (e) => {
    if (active) { if (e.pointerId === active.id) active.session.move(e); return; }
    if (down && e.pointerId === down.id && Math.hypot(e.clientX - down.x, e.clientY - down.y) > TAP) down = null;
    if (e.target !== canvas || e.buttons) { if (over) leaveHover(); return; }
    const now = performance.now();
    if (now - lastHover < HOVER_MS) return;
    lastHover = now;
    let cur = null, who = null;
    for (const o of owners) if (o.tool === tool() && (cur = o.hover?.(e) ?? null)) { who = o; break; }
    if (over && over !== who) over.leave?.();
    over = who;
    if (cur) canvas.dataset.cur = cur; else delete canvas.dataset.cur;
  });
  window.addEventListener('pointerup', (e) => {
    if (active) {
      if (e.pointerId !== active.id) return;
      const s = active.session;
      finish();
      if (s.up(e) === 'tap') for (const f of taps) f(e); // a press that only clicked: the pick's too
      return;
    }
    const d = down;
    down = null;
    if (d && e.pointerId === d.id && e.target === canvas && Math.hypot(e.clientX - d.x, e.clientY - d.y) <= TAP) for (const f of taps) f(e);
  });
  window.addEventListener('pointercancel', (e) => {
    down = null;
    if (active && e.pointerId === active.id) cancel();
  });
  canvas.addEventListener('pointerleave', () => { if (!active) leaveHover(); });

  const typing = (e) => /^(input|textarea|select)$/i.test(e.target?.tagName ?? '') || e.target?.isContentEditable;
  const KEY = { m: 'move', d: 'disturb' };
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { // after the others: one that took the Escape (a gesture's) has marked it
      if (e.defaultPrevented) return;
      cancel();
      for (const f of cancels) f();
      return;
    }
    const t = KEY[e.key?.toLowerCase()];
    if (!t || e.repeat || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || typing(e)) return;
    const back = borrowed?.back ?? tool(); // M held then D: the tool it was before the first
    const r = use(t);
    if (r.ok) borrowed = { key: e.key.toLowerCase(), back, t0: performance.now() };
    else if (r.reason) say(r.reason); // M with Move unavailable: why, said
  });
  window.addEventListener('keyup', (e) => {
    if (!borrowed || e.key.toLowerCase() !== borrowed.key) return;
    if (performance.now() - borrowed.t0 < HOLD_MS) { borrowed = null; return; } // a tap: the pick stays
    borrowed.done = true; // a hold: back to the tool it was, now or when the press ends
    if (!active) finish();
  });

  emit();
  return {
    add(o) { owners.push(o); owners.sort((a, b) => b.prio - a.prio); },
    tap: (f) => { taps.add(f); },
    tool, use, sync, cancel, busy: () => !!active, reason,
    onCancel: (f) => { cancels.add(f); }, // f() on Escape, after the press is cancelled (move.js: the pending Go)
    onTool(f) { subs.add(f); f(tool(), canMove()); }, // f(tool, canMove) now and on every change
  };
}
