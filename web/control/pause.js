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
// has not shown yet (asked: true | false | null; proto/inflight.js askedValues). Pure.
import { inflight } from './proto/inflight.js';
import { liveNode, stateWord } from './notice/index.js';
import { button, el, lockNode, num, retitle, tag, toggle } from './ui.js';

export function state(paused, asked) {
  if (asked === true && !paused)
    return 'pausing';
  if (asked === false && paused)
    return 'resuming';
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
export function pauseControl(send, { busy = /** @type {() => boolean} */ (() => false), up = /** @type {() => boolean} */ (() => true), changed = () => {} } = {}) {
  let paused = false, shown = null, t = null;
  const askedOn = () => inflight.askedValues('sim.pause')?.on ?? null; // what this page asked and the host has not shown yet
  const ico = el('i', { class: 'ico', 'aria-hidden': 'true' }), lbl = el('span', { class: 'lbl' }, 'Pause');
  // a toggle (its aria-pressed is the look): its click flips it, the onChange asks the host, then paint() shows what the host says.
  // hidden until hello says there is a simulation (the keys wait for it too). The icon is a phone's.
  const face = document.createDocumentFragment(); // the button's own children: the icon, then the label (no wrapper: the look's selectors)
  face.append(ico, lbl);
  const pauseT = toggle({ label: face, shape: 'pill', attrs: { class: 'pause', 'data-s': 'running', hidden: '' },
    onChange: () => {
      try {
        ask(!(shown === 'paused' || shown === 'pausing'));
      }
      finally {
        pauseT.set(VIEW[state(paused, askedOn())].on);
      }
    } });
  const pauseBtn = tag(pauseT.root, 'sim.pause', 'bar.pause');
  const clock = el('span', { class: 'when' }, '');
  const resumeLbl = el('span', {}, 'Resume');
  const resume = button(resumeLbl, () => ask(false), { variant: 'primary' });
  const badge = liveNode(el('div', { class: 'sys paused-badge', hidden: '' },
    el('b', {}, 'Paused'), clock, resume), 'polite');
  // the send begins the wait (inflight: a refusal or the lapse repaints below)
  const ask = (on) => {
    send(on);
    paint();
  };
  // the keys' gate: the button's (a sim, shown) and the link's
  const live = () => !pauseBtn.hidden && up();
  document.addEventListener('keydown', (e) => { // Space while paused: Resume (not while typing in a field, nor mid-press)
    if (!live())
      return;
    if (e.key === ' ' && shown === 'paused' && !busy() && !(/** @type {Element} */ (e.target)).closest?.('input, select, textarea, button')) {
      e.preventDefault();
      ask(false);
    }
    else if ((e.key === 'p' || e.key === 'P') && !e.ctrlKey && !e.metaKey && !e.altKey && !e.repeat // P: pause or resume
      && !(/** @type {Element} */ (e.target)).closest?.('input, select, textarea'))
      ask(!(shown === 'paused' || shown === 'pausing'));
  });

  function paint() {
    const s = state(paused, askedOn());
    if (s === shown)
      return;
    shown = s;
    const v = VIEW[s];
    lbl.textContent = v.label;
    retitle(pauseBtn, v.title);
    pauseBtn.setAttribute('aria-label', v.title);
    pauseBtn.dataset.s = s;
    pauseT.set(v.on);
    badge.hidden = !v.badge;
    lockNode(resume, s === 'resuming' || null); // true while Resume is on its way: the reason-free lock
    changed(); // the page's gate reads paused from here (main.js: its lock; the Disturb card follows it)
  }
  inflight.on((key) => {
    if (key === 'sim.pause')
    paint();
  }); // a refusal or the lapse of the press: shown the host's
  return {
    button: pauseBtn, badge,
    hello(sim) {
      inflight.drop('sim.pause');
      paused = !!sim?.paused;
      pauseBtn.hidden = !sim;
      paint();
    },
    frame(f) {
      paused = !!f.paused;
      if (f.t !== t) {
        t = f.t;
        stateWord(clock, `t ${num(f.t, 2)} s`);
      }
      paint();
    },
    failed() {
      paint();
    },
    // the states the simulation is held in (pausing too: a target sent now would be refused; resuming: the host has not shown the Resume yet);
    // before the hello (shown null) it is not paused. The gate reads this (main.js facts): a pausing or resuming page locks what a pause refuses
    paused: () => shown === 'paused' || shown === 'pausing' || shown === 'resuming',
  };
}
