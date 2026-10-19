// The hand on the plate (Disturb card, "Hands" on): click the plate to hit it with a hammer — the longer the
// button is held the harder, a ring fills around the press and turns red at the cap — or press and drag to push it
// with a hand: a force along the drag, growing with its length, for as long as the button is down (streamed to the
// host, which ends it if the page goes quiet). Both are commands (gmodel.js, host/primitive.py); the page runs no
// control. Over the plate the cursor says what a click and a drag do; empty space orbits as ever. Escape or a
// second finger cancels a push. Nothing here when the machine is being moved by hand (Stream, Move: drag.js owns
// the plate then) or is not the simulated one.
import { BEAT_MS, MOVE_PX, SEND_MS, hitMsg, impulseOf, pushMsg, pushOf, ring, sayHit, sayPush, streamMsg, endMsg, HINTS } from './gmodel.js';

// v: viewer; loads: draw.js; hud: ghud.js; radius: the plate's (mm); controls: the orbit's;
// ctx: {send(msg), enabled() -> bool, caps() -> {push (N), hit (N·s)} | null}
export function attachGesture(v, loads, hud, radius, controls, ctx) {
  const { THREE } = v, canvas = v.renderer.domElement, ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  const tip = document.createElement('div');
  tip.className = 'gest-tip';
  tip.hidden = true;
  tip.append(Object.assign(document.createElement('span'), { className: 'ic' }), document.createElement('span'));
  document.body.append(tip);
  let press = null, hovering = false, frame = 0, timer = 0, beat = 0, queued = null, lastSent = 0, current = null;

  const rayAt = (e) => {
    const r = canvas.getBoundingClientRect();
    ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, v.camera);
    return ray.ray;
  };
  function onPlate(e) { // the pressed point on the plate's top: {P, xy} | null
    const n = loads.plateNormal(), c = loads.onTop([0, 0]);
    const p = rayAt(e).intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(n, c), new THREE.Vector3());
    if (!p) return null;
    const off = p.clone().sub(c), ex = loads.onTop([1, 0]).sub(c), ey = loads.onTop([0, 1]).sub(c);
    const xy = [off.dot(ex), off.dot(ey)];
    return Math.hypot(...xy) <= radius ? { P: p, xy } : null;
  }
  function say(e, icon, text) {
    tip.children[0].textContent = icon;
    tip.children[1].textContent = text;
    tip.style.left = `${e.clientX + 16}px`;
    tip.style.top = `${e.clientY + 16}px`;
    tip.hidden = false;
  }
  function unhover() {
    if (hovering) { hovering = false; hud.hover(false); canvas.classList.remove('hands'); }
    if (!press) tip.hidden = true;
  }
  function flush() { // the newest vector, if one waits
    timer = 0;
    if (queued) { ctx.send(streamMsg(queued)); queued = null; lastSent = performance.now(); }
  }
  function stream(vec) { // at most one a SEND_MS, the last one always; repeated while the hand rests (the host lets a
    current = vec; // stream go after TTL of silence: the page that stopped, not the one that holds still)
    queued = vec;
    const wait = SEND_MS - (performance.now() - lastSent);
    if (wait <= 0) flush();
    else if (!timer) timer = setTimeout(flush, wait);
  }
  function charging() { // the hit's ring, one animation frame at a time while the button is down on the spot
    frame = 0;
    if (!press || press.pushing) return;
    const ms = performance.now() - press.t0, r = ring(ms), c = ctx.caps();
    hud.ring(press.xy, r.sweep, r.full);
    if (c) say(press.at, '🔨', r.full ? `${sayHit(c.hit)} (max)` : sayHit(impulseOf(ms, c.hit)));
    if (!r.full) frame = requestAnimationFrame(charging); // at the cap nothing changes: the ring stays red
  }
  function endPress(send) {
    const p = press;
    press = null;
    cancelAnimationFrame(frame);
    frame = 0;
    clearTimeout(timer);
    clearInterval(beat);
    timer = beat = 0;
    current = null;
    if (p?.pushing) {
      if (send && queued) ctx.send(streamMsg(queued));
      ctx.send(endMsg());
    }
    queued = null;
    hud.ring(null);
    hud.arrow(null);
    tip.hidden = true;
    if (controls) controls.enabled = true;
    return p;
  }

  // capture: before the orbit controls, the part picker and the plate drag see the press
  canvas.parentElement.addEventListener('pointerdown', (e) => {
    if (press && e.isPrimary) endPress(false); // a release that never came
    if (e.target !== canvas || !e.isPrimary || e.button !== 0 || !ctx.enabled() || !ctx.caps()) return;
    const hit = onPlate(e);
    if (!hit) return;
    e.stopPropagation();
    e.preventDefault();
    press = { id: e.pointerId, x: e.clientX, y: e.clientY, t0: performance.now(), pushing: false, at: e, ...hit };
    if (controls) controls.enabled = false;
    unhover();
    hud.hover(true);
    frame = requestAnimationFrame(charging);
  }, true);

  window.addEventListener('pointermove', (e) => {
    if (!press) {
      if (e.target !== canvas || !ctx.enabled() || !ctx.caps()) { unhover(); return; }
      const over = !!onPlate(e);
      if (!over) { unhover(); return; }
      if (!hovering) { hovering = true; hud.hover(true); canvas.classList.add('hands'); }
      say(e, HINTS.plate.icon, HINTS.plate.text);
      return;
    }
    if (e.pointerId !== press.id) return;
    press.at = e;
    const c = ctx.caps();
    if (!c) return;
    if (!press.pushing) {
      if (Math.hypot(e.clientX - press.x, e.clientY - press.y) < MOVE_PX) return;
      press.pushing = true; // a drag: a push, and not a hit
      cancelAnimationFrame(frame);
      frame = 0;
      hud.ring(null);
      ctx.send(pushMsg(press.xy));
      beat = setInterval(() => { if (current) ctx.send(streamMsg(current)); }, BEAT_MS);
    }
    const Q = rayAt(e).intersectPlane(new THREE.Plane(new THREE.Vector3(0, 0, 1), -press.P.z), new THREE.Vector3());
    const p = Q && pushOf(press.P.toArray(), Q.toArray(), c.push);
    if (!p) { hud.arrow(null); stream([0, 0, 0]); say(e, '✋', 'drag to push'); return; }
    hud.arrow(press.P, p.dir, 24 + 110 * (p.force / c.push), 3 + 9 * (p.force / c.push));
    stream(p.dir.map((x) => x * p.force));
    say(e, '✋', sayPush(p.force));
  });

  window.addEventListener('pointerup', (e) => { // the window's: a release off the canvas (a sheet over it) still lands
    if (!press || e.pointerId !== press.id) return;
    const ms = performance.now() - press.t0, c = ctx.caps(), p = endPress(true);
    if (!p.pushing && c) {
      const n = loads.plateNormal().negate(); // the hammer comes down on the plate: against its normal
      ctx.send(hitMsg(p.xy, [n.x, n.y, n.z], impulseOf(ms, c.hit)));
    }
  });
  canvas.addEventListener('pointercancel', () => endPress(false));
  canvas.addEventListener('pointerleave', () => { if (!press) unhover(); });
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && press) endPress(false); });
  window.addEventListener('pointerdown', (e) => { // a second finger: cancelled, and not the orbit's either
    if (press && !e.isPrimary) { endPress(false); e.stopPropagation(); }
  }, true);

  return { cancel: () => endPress(false), unhover };
}
