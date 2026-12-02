// The hands on the machine (the Disturb tool; the view's state, view.js): a press on the plate, its rim (or anywhere
// with Alt), the ball or the table (gpick.js, gtarget.js) is one gesture, its target by the position and its kind by the
// dock (Hit | Hold | Sine | Wind). A click is an impulse, linear in how long it is held (the ring fills to the cap); a
// drag is a level: its magnitude the drag's length over the plate's radius on the screen, its direction the drag, held to
// the cap. Hit streams it while it is held; Hold keeps it on release (until its ✕); Sine loops a wiggle at its own
// frequency; Wind sends a gust on release. Shift on release holds in any kind. Every command is a host primitive
// (host/world/primitive.py); the page runs no control. Escape: see escapeStep (gmodel.js). Nothing here when paused or not
// the Disturb tool. Owner of the Disturb tool's press (pointer.js); the plate drag (web/control/drag.js) never gets it.
// Size: 228 lines, over the 150 target, kept whole (Phase 10 checked): one press state machine. Its shared state is press (the
// one press: target, samples, streaming, loop, sweep), lit (the target the hover lights) and frame (the charge ring's animation
// frame); claim, move, up, cancel, hover, the HUD wiring and Escape all read or write that state in the same step. Moved out, each
// with its own state or none: the stream pacing (gpacer.js: timer, beat, queued, lastSent), the drag level (glevel.js: pure), the
// sends and their refusal count (ghand.js), the kind-to-command mapping (gcommand.js: pure). The rest cannot move without new shared
// state: charging, clear and the release write press and the HUD in one step.
import { policy } from '../policy.js';
import { DIRS, capPct, charge, endMsg, escapeStep, impulseOf, moveThreshold, ring,
  streamMsg } from './gmodel.js';
import { makePacer } from './gpacer.js';
import { makeHand } from './ghand.js';
import { handLevel } from './glevel.js';
import { LABEL, clickDirOf, dirWordOf, headOf, liveSay, releaseOf, streamsIn } from './gcommand.js';
import { analyse } from './gloop.js';
import { TARGETS, holdMsg, loopMsg, noiseMsg, startMsg, tapMsg } from './gtarget.js';
import { ESC, onEscape } from '../pointer.js';
import { num } from 'hwc/ui/format.js';

export { liveSay }; // the live line’s words (gcommand.js): the tests and the HUD take them from here

const BALL_ARROW = 30; // mm: the length of the ghost arrow over the ball or the table

// v: viewer; loads: draw.js (plateNormal); hud: ghud.js; picker: gpick.js; router: pointer.js;
// ctx: {send(msg), enabled() -> bool (the tool, not paused), caps() -> {stream, hit} (the host's, by target cap key) | null,
//   state() -> {kind, lift, pct, dir, twist} (live), set(patch) (the view's: the dock and card follow),
//   ui(state | null) (guia.js: {phase: charge | drag | loop, key, frac, level?, f?, f1?})}
export function attachGesture(v, loads, hud, picker, router, ctx) {
  const ui = (s) => ctx.ui?.(s);
  const S = () => ctx.state();
  let press = null, lit = null, frame = 0;
  const { hand, refused } = makeHand(ctx); // every send; a refusal is counted there (ghand.js)
  const pacer = makePacer(hand);
  const capOf = (T, which) => capPct(ctx.caps()[which][T.cap], S().pct); // the host's cap for the target, scaled

  function unhover() { // only when something is lit: the router leaves on every press and every move off a target
    if (!lit) return;
    lit = null;
    hud.hover(null);
    if (!press) ui(null);
  }
  function stream(vec) { press.last = vec; pacer.push(vec); } // the stream's vector: the press keeps it (a Hold, a beat), the pacer sends it
  function stopStream() { // the host's stream ends (the hand has let go, or the level is held / looped instead)
    pacer.stop();
    if (press?.streaming) { press.streaming = false; hand(endMsg); }
  }
  function charging() { // the hit's ring, one animation frame at a time while the button is down on the spot
    frame = 0;
    if (!press || press.pushing) return;
    const ms = performance.now() - press.t0, r = ring(ms), J = impulseOf(ms, capOf(press.T, 'hit')), T = press.T;
    hud.ring(press.hit.P, press.hit.n, r.sweep, r.full, press.key);
    hud.say(`${LABEL.hit} ${J} ${T.unitS} · ${Math.round(100 * charge(ms))} %`, 'live', charge(ms));
    ui({ phase: 'charge', key: press.key, frac: charge(ms), J, unit: T.unitS });
    if (!r.full) frame = requestAnimationFrame(charging); // at the cap nothing changes: the ring stays red
  }
  function clear() { // nothing of a press is drawn
    cancelAnimationFrame(frame);
    frame = 0;
    hud.ring(null);
    hud.arrow(null);
    hud.twist(0, null);
    hud.ripple(false);
    ui(null);
  }
  function endPress(send) {
    const p = press;
    if (p?.streaming && send && pacer.pending()) hand(() => streamMsg(pacer.pending()));
    stopStream();
    press = null;
    clear();
    return p;
  }
  // the level now held until its ✕: a Hold on release, a Shift on release in any kind but Wind
  function hold() {
    const p = press;
    if (!p?.streaming || p.key === 'table' || !p.last || Math.hypot(...p.last) < 1e-6) return false;
    stopStream(); // its end may be refused, and that cancels the press
    if (press !== p) return false;
    hand(() => holdMsg(p.T, p.hit.xy, p.last));
    press = null;
    clear();
    return true;
  }
  // a wiggle looped: a sine at the frequency the hand has (the stream ends; the level is no longer sent)
  function enterLoop(p, a) {
    stopStream();
    p.loop = a;
    hud.arrow(null);
  }
  function commitLoop() {
    const p = press, c = ctx.caps(), a0 = p?.loop;
    if (!a0) return;
    const a1 = c && analyse(p.samples, capOf(p.T, 'stream')), sweep = a1 && Math.abs(a1.f / a0.f - 1) > 0.3;
    const l = { f: a0.f, amp: a0.amp, axis: a0.axis, ...(sweep ? { f1: a1.f } : {}) };
    hand(() => loopMsg(p.T, p.hit.xy, l));
    press = null;
    clear();
  }
  // the level the hand makes now: {vec, level, frac, dir} | null (glevel.js)
  const level = (p, e) => handLevel(p, e, { picker, cap: capOf(p.T, 'stream'), lift: S().lift });
  // past the threshold: a push (a stream), or a wind's drag, which the release sends. A refused start ends the press here (the card
  // hears it from the hand's refusal too): no level is streamed and no beat is set for a press the host never began
  function startDrag(p, e) {
    p.pushing = true;
    p.R = picker.radiusPx();
    cancelAnimationFrame(frame);
    frame = 0;
    hud.ring(null);
    if (!streamsIn(S().kind)) return true;
    if (!hand(() => startMsg(p.T, p.hit.xy))) { if (press === p) endPress(false); return false; }
    p.streaming = true;
    pacer.beat(() => { if (p.last && !p.loop) hand(() => streamMsg(p.last)); });
    return true;
  }
  function drag(p, e) {
    if (!p.pushing && !startAfterMove(p, e)) return;
    const s = S(), L = level(p, e), vec = L ? L.vec : [0, 0, 0], frac = L ? L.frac : 0, cap = capOf(p.T, 'stream');
    const Q = p.T.kind === 'torque' ? null : picker.flat(e, p.hit.P.z); // the cursor's projection on the plate's plane
    const wave = recordSamples(p, vec, cap);
    if (s.kind === 'sine' && wave && !p.loop) enterLoop(p, wave); // a wiggle is a loop by itself
    if (p.loop) { showLoop(p, wave); return; }
    drawHand(p, L, Q, frac);
    if (streamsIn(s.kind) && L) stream(vec);
    if (press !== p) return; // a refused stream ended the press (the card cancels it): nothing of this move is drawn on a dead press
    if (L) sayLive(p, s, L, frac, cap);
    ui({ phase: 'drag', key: p.key, frac, level: L?.level, f: wave?.f });
  }
  // the press's moves before the drag starts: below the threshold, nothing; past it, the drag starts (false: the start was refused)
  function startAfterMove(p, e) {
    if (Math.hypot(e.clientX - p.x, e.clientY - p.y) < moveThreshold(e.pointerType)) return false;
    return startDrag(p, e);
  }
  // the hand's recent levels, within the gesture window; the wave they make (null: none)
  function recordSamples(p, vec, cap) {
    const t = performance.now();
    p.samples.push({ t, v: vec });
    while (p.samples.length && t - p.samples[0].t > 1.5 * policy.gesture.window) p.samples.shift();
    return analyse(p.samples, cap);
  }
  // the hand's frequency now is the loop's: shown, not sent
  function showLoop(p, wave) {
    ui({ phase: 'loop', key: p.key, f: p.loop.f, f1: wave && Math.abs(wave.f / p.loop.f - 1) > 0.3 ? wave.f : undefined, frac: 1 });
    hud.say(`SINE ${num(p.loop.f, 1)} Hz`, 'live', 1);
  }
  // the hand's mark: a twist of the rim, an arrow from the press to the cursor, the table's ripple
  function drawHand(p, L, Q, frac) {
    if (p.T.kind === 'torque') hud.twist(p.theta0, L ? p.sweep : 0.01);
    else if (L && Q) hud.arrow(p.hit.P.toArray(), Q.toArray(), p.key, { thick: 3 + 9 * frac, red: frac >= 1 }); // tail at the press, head at the cursor
    else hud.arrow(null);
    if (p.key === 'table') hud.ripple(true, frac);
  }
  function sayLive(p, s, L, frac, cap) {
    const dirText = dirWordOf(p.T.kind === 'torque', L.dir);
    hud.say(liveSay(headOf(s.kind, p.T.kind === 'torque'), p.T.unit, L.level, frac, dirText, cap), 'live', frac);
  }
  // the click's direction: the plate's normal (down onto it), the rim's twist sign, the ball's and the table's the dock's arrow
  const clickDir = (p) => clickDirOf(p.key, { normal: p.key === 'plate' ? loads.plateNormal().negate().toArray() : null, twist: S().twist, dir: DIRS[S().dir] });
  // the release: the level held, the gust sent, or the click's impulse. Its line is cleared after its sends, unless one of them was
  // refused: a refusal says its own line (failed → view.js result) and must stay there
  function gesturesEnd(e) {
    const p = press, s = S(), n = refused();
    const settle = () => { if (refused() === n) hud.clearSay(); };
    const a = releaseOf({ kind: s.kind, shift: e.shiftKey, pushing: p.pushing, looped: !!p.loop });
    if (a === 'loop') { commitLoop(); return; }
    if (a === 'tap') { // a click: its impulse (a cap of 0 % sends nothing)
      const J = impulseOf(performance.now() - p.t0, capOf(p.T, 'hit'));
      endPress(true);
      hud.clearSay();
      if (J > 0) hand(() => tapMsg(p.T, p.hit.xy, J, clickDir(p)));
      return;
    }
    if (a === 'sine') { endPress(true); if (refused() === n) hud.result('No wiggle detected', 'bad'); return; }
    if (a === 'gust') { // a gust: the level's size, along the level's direction
      const L = level(p, e);
      endPress(false);
      if (L && L.level > 0) hand(() => noiseMsg(p.T, p.hit.xy, L.level, L.dir, ctx.windS()));
      settle();
      return;
    }
    if (a === 'hold' && hold()) return; // a refused hold ends the press as a push does
    endPress(true);
    settle();
  }

  function claim(e) {
    if (!ctx.enabled() || !ctx.caps()) return null;
    const hit = picker.pick(e);
    if (!hit) return null;
    const T = TARGETS[hit.key], theta = hit.xy ? Math.atan2(hit.xy[1], hit.xy[0]) : 0;
    press = { id: e.pointerId, x: e.clientX, y: e.clientY, t0: performance.now(), pushing: false, streaming: false, at: e,
      key: hit.key, T, hit, samples: [], last: null, loop: null, sweep: 0, theta, theta0: theta, R: 0 };
    hud.hover(hit.key);
    hud.clearSay();
    lit = hit.key;
    frame = requestAnimationFrame(charging);
    return { move, up, cancel: () => endPress(false), second: () => { endPress(false); return true; } };
  }

  function move(e) {
    if (!press || e.pointerId !== press.id || !ctx.caps()) return;
    press.at = e;
    drag(press, e);
  }
  function up(e) {
    if (!press || e.pointerId !== press.id) return;
    gesturesEnd(e);
  }

  function hover(e) { // the cursor and the lit surface while the hand is over a target; the ghost arrow where a click goes
    if (!ctx.enabled() || !ctx.caps()) return null;
    const over = picker.pick(e);
    if (!over) { unhover(); return null; }
    if (lit !== over.key) { lit = over.key; hud.hover(over.key); }
    if ((over.key === 'ball' || over.key === 'table') && !press) {
      const P = over.P.toArray(), d = DIRS[S().dir];
      hud.arrow(P, P.map((c, i) => c + d[i] * BALL_ARROW), over.key, { ghost: true, thick: 4 });
    }
    return 'hands';
  }

  // Escape: a press in progress is pointer.js's (escapeStep is null then, and the press cancels); else Lift off, the kind
  // back to Hit, the tool back to Move — the ladder claims the key (onEscape), so the press and the onCancel hooks wait
  const offEscape = onEscape(() => {
    const s = S(), step = escapeStep({ pressing: !!press, lift: s.lift, kind: s.kind, tool: router.tool() });
    if (!step) return false;
    if (step === 'tool') router.use('move');
    else ctx.set(step === 'lift' ? { lift: false } : { kind: 'hit' });
    return true;
  }, ESC.ladder);

  router.add({ name: 'hands', tool: 'disturb', prio: 1, claim, hover, leave: unhover });
  return { cancel: () => endPress(false), unhover, dispose() { offEscape(); router.remove('hands'); endPress(false); } };
}
