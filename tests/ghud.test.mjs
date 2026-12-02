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

const { makeHud, plainWords } = await import('../web/control/disturb/ghud.js');

// a plate of radius 60 mm on the table, with one frame mesh of the table (lit by the table hover) and the view's three members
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
  r.hud.hover('rim');
  assert.deepEqual(vis(), [false, true, true, false]);
  r.hud.hover('ball');
  assert.deepEqual(vis(), [false, false, false, true]);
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
