// The Pitcher card's aim pad (Phase 9: split from pitcher.js): the plate from above, x right, y up (SVG y down). Drag the ball for where
// it should land, the hand on the rim for the side it comes from. Its one state is the grab (which of the two a pointer holds); it holds
// no shot: the card passes the shot to draw(shot) and hears the aim (onAim(x, y), mm) and the side (onAzimuth(deg)) it asks for.
// A pointer that outruns the pad keeps its grab (the pad captures it). Nothing here sends a command.
import { svg } from 'hwc/ui/dom.js';
import { DEG_PER_RAD, RAD_PER_DEG } from 'hwc/shared/units.js';
import { stateWord } from 'hwc/control/notice.js';
import { tag } from 'hwc/control/ui.js';

// Keep (x, y) within R: the axis being moved gives way.
export function clampDisc(xy, R, moved) {
  const other = 1 - moved;
  if (Math.hypot(...xy) <= R)
    return xy;
  const out = [...xy];
  out[moved] = Math.sign(xy[moved]) * Math.sqrt(Math.max(0, R * R - xy[other] ** 2));
  return out;
}

/**
 * @param {number} plate the plate's radius (mm)
 * @param {{ onAim: (xy: number[]) => void, onAzimuth: (deg: number) => void }} on
 * @returns {{ root: SVGSVGElement, draw: (shot: { aim: number[], azimuth: number, by: string, distance: number }) => void, envelope: (r_mm: number) => void }}
 */
export function pitchPad(plate, { onAim, onAzimuth }) {
  const R = plate * 1.1, P = plate * 1.2, bR = plate * 0.08; // R: the hand's rim, and how far off the plate one aims
  const pad = tag(svg('svg', { viewBox: `${-P} ${-P} ${2 * P} ${2 * P}`, class: 'pad', role: 'img', 'aria-label': 'aim the throw' }), 'sim.preview', 'pitcher.preview');
  const env = svg('circle', { class: 'env', r: 0 }), envText = svg('text', { class: 'env-t', 'text-anchor': 'middle' });
  stateWord(envText, 'Balance verified');
  const way = svg('line', { class: 'way' }), hand = svg('circle', { class: 'handle', r: bR * 0.8 });
  const ball = svg('circle', { class: 'ball', r: bR });
  pad.append(svg('circle', { class: 'rim', r: R }), svg('circle', { class: 'plate', r: plate }),
    svg('line', { class: 'cross', x1: -plate, x2: plate }), svg('line', { class: 'cross', y1: -plate, y2: plate }),
    env, envText, way, hand, ball);

  let grab = null; // 'ball' | 'hand' | null: the pointer's part of the pad
  const at = (e) => {
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(pad.getScreenCTM().inverse());
    return [p.x, -p.y];
  };
  ball.addEventListener('pointerdown', (e) => {
    grab = 'ball';
    pad.setPointerCapture(e.pointerId);
  });
  hand.addEventListener('pointerdown', (e) => {
    grab = 'hand';
    pad.setPointerCapture(e.pointerId);
  });
  pad.addEventListener('pointermove', (e) => {
    if (!grab)
      return;
    const p = at(e);
    if (grab === 'ball')
      onAim(clampDisc(p, R, 0).map(Math.round));
    else onAzimuth(Math.round(Math.atan2(p[1], p[0]) * DEG_PER_RAD + 360) % 360);
  });
  const release = () => {
    grab = null;
  };
  pad.addEventListener('pointerup', release);
  pad.addEventListener('pointercancel', release);

  return {
    root: pad,
    // the ball where the aim puts it, the hand on the rim at the side, and the line between them (hidden where there is no side)
    draw(shot) {
      const [x, y] = shot.aim, a = shot.azimuth * RAD_PER_DEG, side = shot.by !== 'rest' && shot.distance > 0;
      ball.setAttribute('cx', String(x));
      ball.setAttribute('cy', String(-y));
      const hx = R * Math.cos(a), hy = -R * Math.sin(a);
      hand.setAttribute('cx', String(hx));
      hand.setAttribute('cy', String(hy));
      way.setAttribute('x1', String(x));
      way.setAttribute('y1', String(-y));
      way.setAttribute('x2', String(hx));
      way.setAttribute('y2', String(hy));
      hand.toggleAttribute('hidden', !side);
      way.toggleAttribute('hidden', !side);
    },
    // the envelope's radius (mm, 0: none) and the label on its rim
    envelope(r_mm) {
      env.setAttribute('r', String(r_mm));
      envText.setAttribute('y', String(-r_mm - P * 0.04));
    },
  };
}
