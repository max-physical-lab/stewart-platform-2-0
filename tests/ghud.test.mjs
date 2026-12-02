// web/control/disturb/ghud.js on happy-dom and three: what the hands draw (the lit target, the charge ring, the drag arrow, the twist's
// arc, the table's ripples) and the one line under the view (a live reading, a result, a clearing). Pinned through the scene graph
// (the group's children in their order, their visibility, geometry and positions), so the split into one module per element keeps
// every drawing the same.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three';
import { install } from './dom.mjs';

install();
const proto = document.createElement('div').constructor.prototype;
proto.showPopover ??= function showPopover() { this.setAttribute('data-open', ''); };
proto.hidePopover ??= function hidePopover() { this.removeAttribute('data-open'); };
const realMatches = proto.matches;
proto.matches = function matches(sel) { if (sel === ':popover-open') return this.hasAttribute('data-open'); return realMatches.call(this, sel); };
globalThis.MutationObserver ??= class { observe() {} };
window.matchMedia ??= () => ({ matches: false, addEventListener() {} });
// a frame loop is the test's to drive: the ripples and the dispose run under this stub (a global rAF left on would keep the run alive)
const frames = [];

function withFrames(fn) {
  const had = [globalThis.requestAnimationFrame, globalThis.cancelAnimationFrame];
  globalThis.requestAnimationFrame = (f) => { frames.push(f); return frames.length; };
  globalThis.cancelAnimationFrame = () => {};
  try { fn(); } finally { [globalThis.requestAnimationFrame, globalThis.cancelAnimationFrame] = had; }
}

// the tokens the marks are coloured by: happy-dom reads the custom properties the page sets on the root
for (const [k, c] of [['--accent', '#0000ff'], ['--pose-roll', '#00ff00'], ['--sky', '#ffff00'], ['--red', '#ff0000']]) document.documentElement.style.setProperty(k, c);
const { makeHud, plainWords } = await import('../web/control/disturb/ghud.js');

// a plate of radius 60 mm on the table, with one frame mesh of the table (lit by the table hover) and the view's three members
// two rotations are the same (q and -q are one rotation)
const sameQ = (a, b) => { const x = a.toArray(), y = b.toArray(); return x.every((c, i) => Math.abs(Math.abs(c) - Math.abs(y[i])) < 1e-9); };

function rig({ ball = () => null } = {}) {
  document.body.querySelectorAll('.gest-line').forEach((n) => n.remove()); // each hud appends its line: one per test
  const frame = { isMesh: true, userData: { name: 'frame/rail' }, material: { emissive: new THREE.Color(0x000000), emissiveIntensity: 0 } };
  const parts = { root: { traverse(cb) { cb(frame); } } };
  const scene = new THREE.Scene();
  const renders = { n: 0 };
  const v = { THREE, scene, render: () => { renders.n++; }, stage: { watchTheme() {} } };
  const loads = { plateNormal: () => new THREE.Vector3(0, 0, 1), onTop: (xy) => new THREE.Vector3(xy[0] ?? 0, xy[1] ?? 0, 10) };
  const hud = makeHud(v, loads, 60, { parts, ball, center: [0, 0] });
  const group = scene.children.find((o) => o.name === 'gesture-hud');
  const [disc, rim, band, orb, ringM, arrow, arc, ...ripples] = group.children;
  return { hud, group, scene, frame, disc, rim, band, orb, ringM, arrow, arc, ripples, renders, v };
}

test('the lit target: the plate lights its disc and rim, the rim its band, the ball its orb (sized to the ball), and off the target all is hidden', () => {
  const r = rig({ ball: () => ({ pos: [10, 20, 30], radius: 5 }) });
  const vis = () => [r.disc, r.rim, r.band, r.orb].map((o) => o.visible);
  r.hud.hover('plate');
  assert.deepEqual(vis(), [true, true, false, false]);
  assert.ok(Math.abs(r.disc.position.z - 10.6) < 1e-9, 'the plate’s marks lie on its top, lifted 0.6 mm');
  assert.equal(r.disc.material.color.getHexString(), '0000ff', 'the plate takes --accent');
  r.hud.hover('rim');
  assert.deepEqual(vis(), [false, true, true, false]);
  r.hud.hover('ball');
  assert.deepEqual(vis(), [false, false, false, true]);
  assert.equal(r.orb.material.color.getHexString(), '00ff00', 'the ball takes its target colour (--pose-roll)');
  assert.equal(r.orb.scale.x, 6, 'the ball’s radius times 1.2');
  assert.deepEqual(r.orb.position.toArray(), [10, 20, 30]);
  r.hud.hover(null);
  assert.deepEqual(vis(), [false, false, false, false]);
});

test('the table: hovering it glows the frame meshes (emissive 0.35), and leaving it puts each back as it was', () => {
  const r = rig();
  r.hud.hover('table');
  assert.equal(r.frame.material.emissiveIntensity, 0.35);
  r.hud.hover('plate');
  assert.equal(r.frame.material.emissiveIntensity, 0, 'the glow is put back');
  assert.deepEqual(r.frame.material.emissive.toArray(), [0, 0, 0]);
});

test('the charge ring: shown at the press, its sweep as a share of the turn (at least 2 %), red when full; null hides it', () => {
  const r = rig();
  r.hud.ring(new THREE.Vector3(1, 2, 3), new THREE.Vector3(0, 0, 1), Math.PI, false, 'plate');
  assert.equal(r.ringM.visible, true);
  assert.equal(r.ringM.geometry.drawRange.count, 6 * Math.round(48 * 0.5), 'half the segments for half a turn');
  assert.deepEqual(r.ringM.position.toArray(), [1, 2, 3 + 1.2]);
  r.hud.ring(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, 1), 0, false, 'plate');
  assert.equal(r.ringM.geometry.drawRange.count, 6 * Math.round(48 * 0.02), 'never less than the 2 % sliver: the press is visible');
  r.hud.ring(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, 1), 2 * Math.PI, true, 'plate');
  assert.equal(r.ringM.material.color.getHexString(), 'ff0000', 'a full ring is red');
  assert.equal(r.ringM.material.opacity, 0.95);
  r.hud.ring(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, 1), 1, false, 'plate');
  assert.equal(r.ringM.material.color.getHexString(), '0000ff', 'a ring under the cap takes its target colour');
  r.hud.ring(null);
  assert.equal(r.ringM.visible, false);
});

test('the drag arrow: from P to Q, pointing along it, its head as long as 0.4 of the arrow up to 18 mm; a zero length hides it', () => {
  const r = rig();
  r.hud.arrow(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 40, 0), 'plate', { thick: 5 });
  assert.equal(r.arrow.visible, true);
  assert.deepEqual(r.arrow.position.toArray(), [0, 0, 0]);
  const shaft = r.arrow.children[0], head = r.arrow.children[1];
  assert.ok(Math.abs(shaft.scale.x - 2.5) < 1e-12, 'the shaft is thick/2 across');
  assert.ok(Math.abs(head.scale.y - 16) < 1e-12, 'head = min(18, 0.4 × 40)');
  assert.ok(Math.abs(head.position.y - (40 - 8)) < 1e-12, 'the head sits at the arrow’s end');
  assert.deepEqual(new THREE.Vector3(0, 1, 0).applyQuaternion(r.arrow.quaternion).toArray().map((x) => Math.round(x * 1e9) / 1e9), [0, 1, 0], 'the arrow points from P to Q');
  assert.equal(shaft.material.color.getHexString(), '0000ff', 'a plate arrow takes its target colour');
  assert.equal(shaft.material.opacity, 0.9);
  r.hud.arrow(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, 40), 'plate', { red: true, ghost: true });
  assert.equal(shaft.material.color.getHexString(), 'ff0000', 'a red arrow is --red');
  assert.equal(shaft.material.opacity, 0.35, 'a ghost is dim');
  assert.deepEqual(new THREE.Vector3(0, 1, 0).applyQuaternion(r.arrow.quaternion).toArray().map((x) => Math.round(x * 1e9) / 1e9), [0, 0, 1], 'the arrow turns with its end');
  r.hud.arrow(new THREE.Vector3(1, 1, 1), new THREE.Vector3(1, 1, 1));
  assert.equal(r.arrow.visible, false);
  r.hud.arrow(null);
  assert.equal(r.arrow.visible, false);
});

test('the twist arc: its geometry is rebuilt only when its sweep moves by half a degree; its position follows at once; null hides it', () => {
  const r = rig();
  r.hud.twist(0.5, 1);
  const g1 = r.arc.children[0].geometry;
  assert.equal(r.arc.visible, true);
  r.hud.twist(0.7, 1 + 0.001); // under half a degree: the same geometry
  assert.equal(r.arc.children[0].geometry, g1);
  r.hud.twist(0.7, 1.5);
  assert.notEqual(r.arc.children[0].geometry, g1, 'a larger sweep is rebuilt');
  const R = 60 * 0.94, L = Math.min(1.9 * Math.PI, Math.max(0.25, 1.5 * 1.3));
  assert.equal(r.arc.children[0].geometry.parameters.radius, R, 'the arc at 94 % of the plate’s radius');
  assert.equal(r.arc.children[0].geometry.parameters.arc, L, 'the arc sweeps the sweep × 1.3 (capped at 1.9 turns’ half)');
  const tip = r.arc.children[1];
  assert.ok(Math.abs(tip.position.x - R * Math.cos(L)) < 1e-9 && Math.abs(tip.position.y - R * Math.sin(L)) < 1e-9, 'a positive sweep ends at the arc’s end');
  const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 0, 1), new THREE.Vector3(0, 0, 1)).multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), 0.7));
  assert.ok(sameQ(r.arc.quaternion, q), 'the arc is turned about the plate’s normal from its start angle');
  r.hud.twist(0.7, -1.5); // a negative sweep: the arc runs back from its start, the tip at the start
  const Lneg = Math.min(1.9 * Math.PI, Math.max(0.25, 1.5 * 1.3));
  const qneg = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), 0.7 - Lneg);
  assert.ok(sameQ(r.arc.quaternion, qneg), 'a negative sweep turns the arc from a0 − L');
  assert.ok(Math.abs(tip.position.x - R) < 1e-9 && Math.abs(tip.position.y) < 1e-9, 'a negative sweep’s tip sits at the start');
  r.hud.twist(null, null);
  assert.equal(r.arc.visible, false);
});

test('the ripples: shown while the table shakes, out from the machine’s centre; stopped and hidden on false', () => withFrames(() => {
  const r = rig();
  r.hud.ripple(true, 0.5);
  frames.at(-1)(performance.now() + 550); // the frame that draws them
  const ripples = r.ripples;
  assert.ok(ripples.every((o) => o.visible && o.position.z === 0.5 && o.position.x === 0), 'three ripples, each at the centre on the floor');
  assert.ok(ripples.every((o) => o.scale.x >= 40 && o.scale.x <= 40 + 120 + 260 * 0.5 + 1e-9), 'the radius grows with the level');
  for (const o of ripples) { // each ripple: its own phase (the i/3 offset), its opacity fading with its travel
    const k = (o.scale.x - 40) / 250;
    assert.ok(Math.abs(o.material.opacity - (1 - k) * 0.5) < 1e-9, 'the opacity fades with the travel (level 0.5)');
  }
  assert.equal(new Set(ripples.map((o) => o.scale.x)).size, 3, 'three phases, three radii');
  r.hud.ripple(false);
  assert.ok(ripples.every((o) => o.visible === false));
  assert.ok(r.renders.n > 0);
}));

test('the line: a live reading shows with its meter; a result shows in plain words; clearSay hides the line', () => {
  const r = rig();
  const line = document.body.querySelector('.gest-line');
  assert.ok(line, 'the line is appended to the body');
  r.hud.say('PUSH 1 N · 40 %', 'live', 0.4);
  assert.equal(line.hasAttribute('data-open'), true);
  assert.equal(line.dataset.tone, 'live');
  assert.equal(line.querySelector('.gest-meter').hidden, false);
  assert.equal(line.querySelector('.fill').style.getPropertyValue('--bar-w'), '40%');
  r.hud.result('settled 1.2 s · 3 %', 'ok');
  assert.equal(line.dataset.tone, 'ok');
  assert.equal(line.querySelector('.gest-meter').hidden, true, 'no meter without a fraction');
  assert.ok(line.textContent.includes('at rest after 1.2 s, 3 %'), `text: ${line.textContent}`);
  r.hud.clearSay();
  assert.equal(line.hasAttribute('data-open'), false);
  r.hud.say('x', 'live', 1.4);
  assert.equal(line.querySelector('.fill').style.getPropertyValue('--bar-w'), '100%', 'the meter is held to 100 %');
  r.hud.say('x', 'live', -0.2);
  assert.equal(line.querySelector('.fill').style.getPropertyValue('--bar-w'), '0%', 'and to 0');
  r.hud.result('refused', 'bad');
  assert.equal(line.dataset.tone, 'bad');
  assert.equal(line.firstElementChild.getAttribute('role'), 'alert', 'a refusal is announced');
  r.hud.result('done', 'ok');
  assert.equal(line.firstElementChild.getAttribute('role'), null, 'a result is not announced');
  r.hud.say('x', 'nonsense', 0.2);
  assert.equal(line.dataset.tone, '', 'an unknown tone is no tone');
});

test('plainWords: the engine’s words become plain English (not settled → not at rest; settled X s → at rest after X s; · → ,)', () => {
  assert.equal(plainWords('not settled · 2 %'), 'not at rest, 2 %');
  assert.equal(plainWords('settled 0.5 s'), 'at rest after 0.5 s');
  assert.equal(plainWords('settled 2 s · ok'), 'at rest after 2 s, ok');
});

test('dispose: the group leaves the scene, the line leaves the page, and the table glow is put back', () => withFrames(() => {
  const r = rig();
  r.hud.hover('table');
  r.hud.dispose();
  assert.equal(r.scene.children.includes(r.group), false);
  assert.equal(document.body.querySelector('.gest-line'), null);
  assert.equal(r.frame.material.emissiveIntensity, 0);
}));

// the repaints: the page is coalesced (start.js), so a change that does not call v.render() is not painted until another draw.
// Each call repaints exactly as the file before the split did (render counts per call, pinned by the scenario in the PR).
test('a lit-target change repaints once, and the same target again does not', () => {
  const r = rig();
  const delta = (f) => { const n = r.renders.n; f(); return r.renders.n - n; };
  assert.equal(delta(() => r.hud.hover('plate')), 1);
  assert.equal(delta(() => r.hud.hover('plate')), 0, 'no change: no repaint');
  assert.equal(delta(() => r.hud.hover('rim')), 1);
  assert.equal(delta(() => r.hud.hover('ball')), 1);
  assert.equal(delta(() => r.hud.hover('table')), 1);
  assert.equal(delta(() => r.hud.hover(null)), 1);
});

test('every other mark call repaints as the file before the split did: ring, arrow, twist and their clears once; the line and the ripples’ start none', () => {
  const r = rig();
  const delta = (f) => { const n = r.renders.n; f(); return r.renders.n - n; };
  const P = new THREE.Vector3(0, 0, 0), Q = new THREE.Vector3(0, 40, 0), N = new THREE.Vector3(0, 0, 1);
  assert.equal(delta(() => r.hud.ring(P, N, 1, false, 'plate')), 1);
  assert.equal(delta(() => r.hud.ring(null)), 1);
  assert.equal(delta(() => r.hud.arrow(P, Q)), 1);
  assert.equal(delta(() => r.hud.arrow(null)), 1);
  assert.equal(delta(() => r.hud.twist(0.3, 1.2)), 1);
  assert.equal(delta(() => r.hud.twist(0.3, null)), 1);
  assert.equal(delta(() => withFrames(() => r.hud.ripple(true, 0.2))), 0, 'the ripples draw on their frame, not at the start');
  assert.equal(delta(() => r.hud.say('x', 'live', 0.4)), 0);
  assert.equal(delta(() => r.hud.result('x', 'ok')), 0);
  assert.equal(delta(() => r.hud.clearSay()), 0);
  assert.equal(delta(() => withFrames(() => r.hud.ripple(false))), 1);
  assert.equal(delta(() => withFrames(() => r.hud.dispose())), 0);
});

test('the marks start hidden and at render order 5 (ghud-base’s hide): every mesh of the group, the arrow and the arc groups included', () => {
  const r = rig();
  const marks = [];
  r.group.traverse((o) => { if (o !== r.group) marks.push(o); });
  assert.ok(marks.length >= 10, `the group holds the marks (${marks.length})`);
  for (const o of marks) {
    assert.equal(o.renderOrder, 5, `${o.type} renderOrder`);
    assert.equal(o.visible, false, `${o.type} starts hidden`);
  }
});

test('the ripples restart after a stop: cancel() forgets the run, so a new start schedules a frame', () => {
  const r = rig();
  withFrames(() => {
    const start = frames.length;
    r.hud.ripple(true, 0.5);
    assert.equal(frames.length, start + 1, 'the first start schedules a frame');
    r.hud.ripple(false);
    const before = frames.length;
    r.hud.ripple(true, 0.5);
    assert.equal(frames.length, before + 1, 'after a stop, a start schedules again (the run was forgotten)');
  });
});
