// The hands on the machine (Disturb card, "Hands" on): a press on the plate, its rim (or anywhere with Alt), the ball
// or the table (gpick.js, gtarget.js) is a click — a hit, harder the longer it is held, a ring fills and turns red at
// the cap — or a drag: a force, a twist, wind or a slide that follows the hand for as long as the button is down
// (streamed to the host, which ends it if the page goes quiet). Also: Shift on release, Space or a second finger
// leaves the level held until its ✕ (pins.js); a drag that wiggles shows its frequency, and L while dragging loops
// it as a periodic load — hold L and speed up for a sweep. All commands (host/primitive.py); the page runs no
// control. Escape cancels. It is the Disturb tool's owner (pointer.js): the press arrives here only with that tool, and
// the plate drag (drag.js) never gets it; nothing here when the machine is not the simulated one.
import { BEAT_MS, MOVE_PX, SEND_MS, charge, endMsg, impulseOf, ring, streamMsg } from './gmodel.js';
import { analyse, WINDOW_MS } from './gloop.js';
import { TARGETS, holdMsg, levelOf, loopMsg, startMsg, tapMsg, twistOf } from './gtarget.js';

const TAU = 2 * Math.PI;

// v: viewer; loads: draw.js; hud: ghud.js; picker: gpick.js; router: pointer.js;
// ctx: {send(msg), enabled() -> bool, caps() -> {stream, hit} (by target cap key) | null,
// ui(state | null): what the dock shows (guia.js): {phase: charge | drag | loop, key, frac, level?, f?}}
export function attachGesture(v, loads, hud, picker, router, ctx) {
  const ui = (s) => ctx.ui?.(s);
  let press = null, lit = null, frame = 0, timer = 0, beat = 0, queued = null, lastSent = 0;

  function unhover() { // only when something is lit: the router leaves on every press and every move off a target
    if (!lit) return;
    lit = null;
    hud.hover(null);
    if (!press) ui(null);
  }
  function flush() { // the newest vector, if one waits
    timer = 0;
    if (queued) { ctx.send(streamMsg(queued)); queued = null; lastSent = performance.now(); }
  }
  function stream(vec) { // at most one a SEND_MS, the last one always; repeated while the hand rests (the host lets a
    press.last = queued = vec; // stream go after TTL of silence: the page that stopped, not the one that holds still)
    const wait = SEND_MS - (performance.now() - lastSent);
    if (wait <= 0) flush();
    else if (!timer) timer = setTimeout(flush, wait);
  }
  function stopStream() { // the host's stream ends (the hand has let go, or the level is held / looped instead)
    clearTimeout(timer);
    clearInterval(beat);
    timer = beat = 0;
    queued = null;
    if (press?.streaming) { press.streaming = false; ctx.send(endMsg()); }
  }
  function charging() { // the hit's ring, one animation frame at a time while the button is down on the spot
    frame = 0;
    if (!press || press.pushing) return;
    const ms = performance.now() - press.t0, r = ring(ms);
    hud.ring(press.hit.P, press.hit.n, r.sweep, r.full, press.key);
    ui({ phase: 'charge', key: press.key, frac: charge(ms) });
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
    if (p?.streaming) { if (send && queued) ctx.send(streamMsg(queued)); }
    stopStream();
    press = null;
    clear();
    return p;
  }
  // the level now the hand's, held until its ✕: Shift on release, Space, a second finger
  function hold() {
    const p = press;
    if (!p?.streaming || p.key === 'table' || !p.last || Math.hypot(...p.last) < 1e-6) return false;
    stopStream();
    ctx.send(holdMsg(p.T, p.hit.xy, p.last));
    press = null;
    clear();
    return true;
  }
  // L: the wiggle looped — a sine at the frequency the hand has, or (L held and sped up) a chirp to the new one
  function loop() {
    const p = press, c = ctx.caps(), a = p && c && analyse(p.samples, c.stream[p.T.cap]);
    if (!a) return;
    stopStream();
    p.loop = a;
    hud.arrow(null);
  }
  function commitLoop() {
    const p = press, c = ctx.caps(), a0 = p?.loop;
    if (!a0) return;
    const a1 = c && analyse(p.samples, c.stream[p.T.cap]), sweep = a1 && Math.abs(a1.f / a0.f - 1) > 0.3;
    const l = { f: a0.f, amp: a0.amp, axis: a0.axis, ...(sweep ? { f1: a1.f } : {}) };
    ctx.send(loopMsg(p.T, p.hit.xy, l));
    press = null;
    clear();
  }
  function level(p, e) { // the hand's level now: {vec, level, length, dir} | null
    const cap = ctx.caps().stream[p.T.cap];
    if (p.T.kind === 'torque') {
      const q = picker.plateXY(e);
      if (!q) return null;
      const th = Math.atan2(q.xy[1], q.xy[0]);
      p.sweep += (th - p.theta) - TAU * Math.round((th - p.theta) / TAU);
      p.theta = th;
      return twistOf(p.sweep, cap);
    }
    const Q = picker.flat(e, p.hit.P.z);
    return Q && levelOf(p.T, p.hit.P.toArray(), Q.toArray(), cap);
  }
  function drag(p, e, c) {
    const cap = c.stream[p.T.cap];
    if (!p.pushing) {
      if (Math.hypot(e.clientX - p.x, e.clientY - p.y) < MOVE_PX) return;
      p.pushing = p.streaming = true; // a drag: a push, and not a hit
      cancelAnimationFrame(frame);
      frame = 0;
      hud.ring(null);
      ctx.send(startMsg(p.T, p.hit.xy));
      beat = setInterval(() => { if (p.last && !p.loop) ctx.send(streamMsg(p.last)); }, BEAT_MS);
    }
    const L = level(p, e), vec = L ? L.vec : [0, 0, 0], frac = L ? L.level / cap : 0;
    const t = performance.now();
    p.samples.push({ t, v: vec });
    while (p.samples.length && t - p.samples[0].t > 1.5 * WINDOW_MS) p.samples.shift();
    const wave = analyse(p.samples, cap);
    if (p.loop) { // L is down: the level is not sent; the hand's frequency now is the sweep's end
      ui({ phase: 'loop', key: p.key, f: p.loop.f, f1: wave && Math.abs(wave.f / p.loop.f - 1) > 0.3 ? wave.f : undefined, frac: 1 });
      return;
    }
    if (p.T.kind === 'torque') hud.twist(p.theta0, L ? p.sweep : 0.01);
    else if (L) hud.arrow(p.hit.P, L.dir, 24 + 110 * frac, 3 + 9 * frac, p.key);
    else hud.arrow(null);
    if (p.key === 'table') hud.ripple(true, frac);
    stream(vec);
    ui({ phase: 'drag', key: p.key, frac, level: L?.level, f: wave?.f });
  }

  function claim(e) {
    if (!ctx.enabled() || !ctx.caps()) return null;
    const hit = picker.pick(e);
    if (!hit) return null;
    const T = TARGETS[hit.key], theta = hit.xy ? Math.atan2(hit.xy[1], hit.xy[0]) : 0;
    press = { id: e.pointerId, x: e.clientX, y: e.clientY, t0: performance.now(), pushing: false, streaming: false, at: e,
      key: hit.key, T, hit, samples: [], last: null, loop: null, sweep: 0, theta, theta0: theta };
    hud.hover(hit.key);
    lit = hit.key;
    frame = requestAnimationFrame(charging);
    return { move, up, cancel: () => endPress(false), second: () => { if (!(press?.pushing && hold())) endPress(false); return true; } };
  }

  function move(e) {
    const c = ctx.caps();
    if (!press || e.pointerId !== press.id || !c) return;
    press.at = e;
    drag(press, e, c);
  }

  function hover(e) { // the cursor and the lit surface while the hand is over a target
    const c = ctx.caps();
    if (!ctx.enabled() || !c) return null;
    const over = picker.pick(e);
    if (!over) { unhover(); return null; }
    if (lit !== over.key) { lit = over.key; hud.hover(over.key); }
    return 'hands';
  }

  function up(e) {
    if (!press || e.pointerId !== press.id) return;
    if (press.loop) { commitLoop(); return; }
    if (press.pushing && e.shiftKey && hold()) return;
    const ms = performance.now() - press.t0, c = ctx.caps(), p = endPress(true);
    if (!p.pushing && c) {
      const dir = p.key === 'plate' || p.key === 'rim' ? (() => { const n = loads.plateNormal().negate(); return [n.x, n.y, n.z]; })() : picker.dir(e);
      ctx.send(tapMsg(p.T, p.hit.xy, impulseOf(ms, c.hit[p.T.cap]), dir));
    }
  }
  window.addEventListener('keydown', (e) => {
    if (!press) return;
    if (e.key === ' ' && press.pushing && hold()) e.preventDefault();
    else if ((e.key === 'l' || e.key === 'L') && press.pushing && !press.loop && !e.repeat) loop();
  });
  window.addEventListener('keyup', (e) => { if ((e.key === 'l' || e.key === 'L') && press?.loop) commitLoop(); });

  router.add({ name: 'hands', tool: 'disturb', prio: 1, claim, hover, leave: unhover });
  return { cancel: () => endPress(false), unhover };
}
