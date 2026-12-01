// Pause (the top bar's SIM section; host/session/policy.py admit, hwc.serve.gate): the simulation stops
// where it is — the host computes nothing, sends no frames, so this page
// draws nothing either (it draws only when a frame comes or the view is
// turned) — and Resume continues from the same state. Every page sees it
// (hello sim.paused, frames paused): the last frame says so and stays shown,
// with a badge over the view whose Resume is one tap. A simulator control,
// like the timescale: a real machine has none (no hello.sim: hidden).
//
// state(paused, asked) -> 'running' | 'pausing' | 'paused' | 'resuming':
// what the host last said (paused) and what this page asked and the host
// has not shown yet (asked: true | false | null; sync.js pending). Pure.
import { pending } from './sync.js';
import { el } from './ui.js';

export function state(paused, asked) {
  if (asked === true && !paused) return 'pausing';
  if (asked === false && paused) return 'resuming';
  return paused ? 'paused' : 'running';
}

// what the button and the badge show in each state
export const VIEW = {
  running: { label: 'Pause', on: false, badge: false, title: 'pause the simulation: nothing computed, nothing drawn; Resume continues where it stood' },
  pausing: { label: 'Pausing…', on: true, badge: false, title: 'asked the host to pause' },
  paused: { label: 'Resume', on: true, badge: true, title: 'continue the simulation from where it stood' },
  resuming: { label: 'Resuming…', on: false, badge: true, title: 'asked the host to resume' },
};

// send(on): to the host ({type: sim, action: pause, on}); busy(): a press on the view is under way (pointer.js),
// in which Space is the press's, not Resume. -> {button, badge, hello(sim), frame(f), failed()}; badge: over the
// view while paused. Keys: P toggles the pause; Space resumes while paused (not while a control has the focus).
// Keys act where the button does: a sim present (hello) and the link up (up()). A machine with no simulation has
// no pause to send (host/session/policy.py would act on it without a button to show it).
export function pauseControl(send, { busy = /** @type {() => boolean} */ (() => false), up = /** @type {() => boolean} */ (() => true) } = {}) {
  const asked = pending();
  let paused = false, shown = null, t = null;
  const ico = el('i', { class: 'ico', 'aria-hidden': 'true' }), lbl = el('span', { class: 'lbl' }, 'Pause');
  // hidden until hello says there is a simulation (the keys wait for it too)
  const button = el('button', { class: 'opt pause', 'aria-pressed': 'false', 'data-s': 'running', 'data-verb': 'sim.pause', 'data-widget': 'bar.pause', hidden: '' }, ico, lbl); // a phone: the icon
  const clock = el('span', { class: 'when' }, '');
  const resume = el('button', { class: 'btn primary' }, 'Resume');
  const badge = el('div', { class: 'sys paused-badge', role: 'status', hidden: '' },
    el('b', {}, 'Paused'), clock, resume);
  // a request the frames never show (a refusal lost, the host gone) lapses: look again then
  const ask = (on) => { asked.ask(on); send(on); paint(); setTimeout(paint, 2100); };
  button.addEventListener('click', () => ask(!(shown === 'paused' || shown === 'pausing')));
  resume.addEventListener('click', () => ask(false));
  // the keys' gate: the button's (a sim, shown) and the link's
  const live = () => !button.hidden && up();
  document.addEventListener('keydown', (e) => { // Space while paused: Resume (not while typing in a field, nor mid-press)
    if (!live()) return;
    if (e.key === ' ' && shown === 'paused' && !busy() && !(/** @type {Element} */ (e.target)).closest?.('input, select, textarea, button')) { e.preventDefault(); ask(false); }
    else if ((e.key === 'p' || e.key === 'P') && !e.ctrlKey && !e.metaKey && !e.altKey && !e.repeat // P: pause or resume
      && !(/** @type {Element} */ (e.target)).closest?.('input, select, textarea')) ask(!(shown === 'paused' || shown === 'pausing'));
  });

  function paint() {
    const s = state(paused, asked.see(paused));
    if (s === shown) return;
    shown = s;
    const v = VIEW[s];
    lbl.textContent = v.label;
    button.title = button.ariaLabel = v.title;
    button.dataset.s = s;
    button.classList.toggle('on', v.on);
    button.setAttribute('aria-pressed', String(v.on));
    badge.hidden = !v.badge;
    resume.disabled = s === 'resuming';
    document.body.classList.toggle('sim-paused', v.badge);
  }
  return {
    button, badge,
    hello(sim) { asked.clear(); paused = !!sim?.paused; button.hidden = !sim; paint(); },
    frame(f) {
      paused = !!f.paused;
      if (f.t !== t) { t = f.t; clock.textContent = `t ${f.t.toFixed(2)} s`; }
      paint();
    },
    failed() { asked.clear(); paint(); },
    paused: () => shown !== 'running', // pausing too: a target sent now would be refused
  };
}
