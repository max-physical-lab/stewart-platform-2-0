// Shows a person where a control is: the page dims but for the control, the light closes in on it and fades by itself (policy.spotlight), at once at the
// next press or key. It follows the control while the page scrolls or a window is laid out again. A picture only: it takes no pointer and no focus.
import { policy } from 'hwc/control/policy.js';
import { setVar } from 'hwc/control/style.js';
import { el } from 'hwc/control/ui.js';

const shown = { end: () => {} }; // ends the one on show

/** @param {any} node @returns {() => void} ends it early */
export function spotlight(node) {
  shown.end();
  const light = el('div', { class: 'spot', 'aria-hidden': 'true' });
  setVar(light, '--spot-ms', `${policy.spotlight.ms}ms`);
  let frame = 0;
  const follow = () => {
    const r = node.getBoundingClientRect();
    setVar(light, '--spot-x', `${r.left}px`);
    setVar(light, '--spot-y', `${r.top}px`);
    setVar(light, '--spot-w', `${r.width}px`);
    setVar(light, '--spot-h', `${r.height}px`);
    frame = requestAnimationFrame(follow);
  };
  const end = () => {
    cancelAnimationFrame(frame);
    policy.clear(timer);
    window.removeEventListener('pointerdown', end, true);
    window.removeEventListener('keydown', key, true);
    light.remove();
  };
  const key = (e) => {
    if (!e.repeat) // (the Enter that picked it, still held)
      end();
  };
  const timer = policy.after(end, policy.spotlight.ms);
  follow();
  document.body.append(light);
  window.addEventListener('pointerdown', end, true);
  window.addEventListener('keydown', key, true);
  shown.end = end;
  return end;
}
