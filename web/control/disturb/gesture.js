// Size: 163 lines, over the 150 target (kept whole): attachGesture is one press state (press, lit, frame) that claim, move and release read together.
// The hands on the machine (the Disturb tool; the view's state, view.js): a press on the plate (or, for Drag and Hit, the ball) is one
// gesture, its kind by the dock's action. Drag: a force along the hand, its magnitude the drag's length over the plate's radius on the
// screen, streamed while the button is down. Rotate: a torque about the plate's centre, its magnitude the hand's sweep around it,
// streamed the same way. Hit: an impulse, linear in how long the press is held (the ring fills to the cap), sent on release. Each is a
// host command (host/world/kinds.py); the page runs no control. Escape: see escapeStep (gmodel.js). Nothing here when paused or not
// the Disturb tool. Owner of the Disturb tool's press (pointer.js); the plate drag (web/control/drag.js) never gets it.
// One press is the state this closure holds: press (target, level, stream), lit (the target the hover lights) and frame (the charge
// ring's animation frame). The stream pacing is gpacer.js, the level glevel.js (pure), the sends and their refusal count ghand.js.
import { capPct, charge, endMsg, escapeStep, impulseOf, moveThreshold, ring, streamMsg, axisWord } from './gmodel.js';
import { makePacer } from './gpacer.js';
import { makeHand } from './ghand.js';
import { handLevel } from './glevel.js';
import { TARGETS, hitMsg, startMsg } from './gtarget.js';
import { ESC, onEscape } from '../pointer.js';
import { sigText } from '../units.js';

const WORD = { drag: 'DRAG', rotate: 'ROTATE', hit: 'HIT' }; // the words of a press by action
// the HUD's live line while a press loads: the word, the level and the cap in the unit, the share of the cap, the direction.
// Non-finite numbers are the dash (sigText), never NaN in words
export const liveSay = (head, unit, level, frac, dirText, cap) =>
  `${head} ${sigText(level, 2)} ${unit} · ${Math.round(100 * frac)} % · ${dirText} · cap ${sigText(cap, 2)} ${unit}`;

// loads: draw.js (plateNormal); hud: ghud.js; picker: gpick.js; router: pointer.js;
// ctx: {send(msg), enabled() -> bool (the tool, not paused), caps() -> {stream, hit} (the host's, by target cap key) | null,
//   state() -> {action, pct} (live), set(patch) (the view's: the dock and card follow),
//   ui(state | null) (guia.js: {phase: charge | drag, key, frac, level?, J?, unit?})}
export function attachGesture(loads, hud, picker, router, ctx) {
  const ui = (s) => ctx.ui?.(s);
  const S = () => ctx.state();
  let press = null, lit = null, frame = 0;
  const { hand, refused } = makeHand(ctx); // every send; a refusal is counted there (ghand.js)
  const pacer = makePacer(hand);
  const capOf = (T, which) => capPct(ctx.caps()[which][T.cap], S().pct); // the host's cap for the target, scaled
  const keyOf = (action, hit) => (action === 'rotate' ? 'spin' : hit.key); // Rotate turns the plate whatever is under the pointer

  function unhover() { // only when something is lit: the router leaves on every press and every move off a target
    if (!lit)
      return;
    lit = null;
    hud.hover(null);
    if (!press)
      ui(null);
  }
  function stopStream() { // the host's stream ends (the hand has let go)
    pacer.stop();
    if (press?.streaming) {
      press.streaming = false;
      hand(endMsg);
    }
  }
  function charging() { // the hit's ring, one animation frame at a time while the button is down
    frame = 0;
    if (!press)
      return;
    const ms = performance.now() - press.t0, r = ring(ms), J = impulseOf(ms, capOf(press.T, 'hit')), T = press.T;
    hud.ring(press.hit.P, press.hit.n, r.sweep, r.full, press.key);
    hud.say(`${WORD.hit} ${J} ${T.unitS} · ${Math.round(100 * charge(ms))} %`, 'live', charge(ms));
    ui({ phase: 'charge', key: press.key, frac: charge(ms), J, unit: T.unitS });
    if (!r.full)
      frame = requestAnimationFrame(charging); // at the cap nothing changes: the ring stays red
  }
  function clear() { // nothing of a press is drawn
    cancelAnimationFrame(frame);
    frame = 0;
    hud.ring(null);
    hud.arrow(null);
    hud.twist(0, null);
    ui(null);
  }
  function endPress(send) {
    const p = press;
    if (p?.streaming && send && pacer.pending())
      hand(() => streamMsg(pacer.pending()));
    stopStream();
    press = null;
    clear();
    return p;
  }
  // the level the hand makes now: {vec, level, frac, dir} | null (glevel.js)
  const level = (p, e) => handLevel(p, e, { picker, cap: capOf(p.T, 'stream') });
  // past the threshold: the stream starts. A refused start ends the press here (the card hears it from the hand's refusal too): no
  // level is streamed and no beat is set for a press the host never began
  function startDrag(p) {
    p.pushing = true;
    p.R = picker.radiusPx();
    if (!hand(() => startMsg(p.action, p.T, p.hit.xy))) {
      if (press === p)
      endPress(false);
      return false;
    }
    p.streaming = true;
    pacer.beat(() => {
      if (p.last)
      hand(() => streamMsg(p.last));
    });
    return true;
  }
  function drag(p, e) {
    if (p.action === 'hit')
      return; // a hit is sent on release, wherever the hand has gone
    if (!p.pushing && (Math.hypot(e.clientX - p.x, e.clientY - p.y) < moveThreshold(e.pointerType) || !startDrag(p)))
      return;
    const L = level(p, e), frac = L ? L.frac : 0, cap = capOf(p.T, 'stream');
    drawHand(p, L, p.T.kind === 'torque' ? null : picker.flat(e, p.hit.P.z), frac);
    if (L) {
      p.last = L.vec;
      pacer.push(L.vec);
    }
    if (press !== p)
      return; // a refused stream ended the press (the card cancels it): nothing of this move is drawn on a dead press
    if (L)
      sayLive(p, L, frac, cap);
    ui({ phase: 'drag', key: p.key, frac, level: L?.level });
  }
  // the hand's mark: the rotate's arc around the plate, or an arrow from the press to the cursor
  function drawHand(p, L, Q, frac) {
    if (p.T.kind === 'torque')
      hud.twist(p.theta0, L ? p.sweep : 0.01);
    else if (L && Q)
      hud.arrow(p.hit.P.toArray(), Q.toArray(), p.key, { thick: 3 + 9 * frac, red: frac >= 1 }); // tail at the press, head at the cursor
    else hud.arrow(null);
  }
  function sayLive(p, L, frac, cap) {
    const torque = p.T.kind === 'torque', dirText = torque ? (L.dir[2] < 0 ? '−z' : '+z') : axisWord(L.dir);
    hud.say(liveSay(WORD[p.action], p.T.unit, L.level, frac, dirText, cap), 'live', frac);
  }
  // the hit's direction: the plate's normal reversed (down onto it), the ball's the way away from the hand (gpick.js)
  const hitDir = (p) => (p.key === 'ball' ? p.hit.dir : loads.plateNormal().negate().toArray());
  // the release: the hit's impulse, or the end of the stream. Its line is cleared after its sends, unless one of them was refused:
  // a refusal says its own line (failed → view.js result) and must stay there
  function release() {
    const p = press, n = refused();
    if (p.action === 'hit') { // its impulse (a cap of 0 % sends nothing)
      const J = impulseOf(performance.now() - p.t0, capOf(p.T, 'hit'));
      endPress(false);
      hud.clearSay();
      if (J > 0)
        hand(() => hitMsg(p.T, p.hit.xy, J, hitDir(p)));
      return;
    }
    endPress(true);
    if (refused() === n)
      hud.clearSay();
  }

  function claim(e) {
    if (!ctx.enabled() || !ctx.caps())
      return null;
    const action = S().action, hit = picker.pick(e, action !== 'rotate');
    if (!hit)
      return null;
    const key = keyOf(action, hit), T = TARGETS[key], theta = hit.xy ? Math.atan2(hit.xy[1], hit.xy[0]) : 0;
    press = { id: e.pointerId, x: e.clientX, y: e.clientY, t0: performance.now(), pushing: false, streaming: false, action,
      key, T, hit, last: null, sweep: 0, theta, theta0: theta, R: 0 };
    hud.hover(key);
    hud.clearSay();
    lit = key;
    if (action === 'hit')
      frame = requestAnimationFrame(charging);
    return { move, up, cancel: () => endPress(false), second: () => {
      endPress(false);
      return true;
    } };
  }

  function move(e) {
    if (!press || e.pointerId !== press.id || !ctx.caps())
      return;
    drag(press, e);
  }
  function up(e) {
    if (!press || e.pointerId !== press.id)
      return;
    release();
  }

  function hover(e) { // the cursor and the lit surface while the hand is over a target
    if (!ctx.enabled() || !ctx.caps())
      return null;
    const action = S().action, over = picker.pick(e, action !== 'rotate');
    if (!over) {
      unhover();
      return null;
    }
    const key = keyOf(action, over);
    if (lit !== key) {
      lit = key;
      hud.hover(key);
    }
    return 'hands';
  }

  // Escape: a press in progress is pointer.js's (escapeStep is null then, and the press cancels); else the tool back to Move — the
  // ladder claims the key (onEscape), so the press and the onCancel hooks wait
  const offEscape = onEscape(() => {
    if (!escapeStep({ pressing: !!press, tool: router.tool() }))
      return false;
    router.use('move');
    return true;
  }, ESC.ladder);

  router.add({ name: 'hands', tool: 'disturb', prio: 1, claim, hover, leave: unhover });
  return { cancel: () => endPress(false), unhover, dispose() {
    offEscape();
    router.remove('hands');
    endPress(false);
  } };
}
