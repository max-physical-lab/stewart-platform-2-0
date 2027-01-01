// The playback bar (web/look/playback.css): what says a recording is playing and moves through it like a video. The indicator (the recording's name and its
// machine, emu or real), play and pause, jump to the start, back, forward, the end, the timeline (scrub), the time, the speed, and Exit. It holds no state of
// the recording: the player's (index.js) is the one, and this is the DOM that shows it and says what was pressed.
import { slider } from 'hwc/ui/index.js';
import { button, el, put, select } from 'hwc/control/ui.js';
import { policy } from 'hwc/control/policy.js';
import { SPEEDS, clock } from './frames.js';

const STEP = 0.01; // s: the timeline's step
const quiet = /** @type {const} */ ({ size: 'sm', variant: 'quiet' });

/** @param {{ play: () => void, pause: () => void, seek: (s: number) => void, jump: (ds: number) => void, speed: (k: number) => void, exit: () => void }} on */
export function playbar(on) {
  const tag = el('span', { class: 'pb-tag' }, 'Playing a recording');
  const name = el('strong', { class: 'pb-name' }), kind = el('span', { class: 'pb-kind' });
  const toggle = button('Play', () => (playing ? on.pause() : on.play()), { size: 'sm', variant: 'primary' });
  const line = slider({ label: { text: 'time', hidden: true }, min: 0, max: 1, step: STEP, value: 0, readout: 'none', valuetext: clock, onInput: (s) => on.seek(s) });
  const time = el('span', { class: 'pb-time' }, '0:00.0');
  const speed = select('speed', SPEEDS.map((k) => [k, `${k}×`]), '1', (k) => on.speed(Number(k)));
  const root = el('section', { class: 'playbar', 'aria-label': 'Recording playback', hidden: true },
    el('div', { class: 'pb-head' }, tag, name, kind, button('Exit', () => on.exit(), { size: 'sm', variant: 'danger' })),
    el('div', { class: 'pb-move' },
      button('⏮', () => on.seek(0), { ...quiet, attrs: { 'aria-label': 'to the start' } }),
      button(`−${policy.playback.jumpS} s`, () => on.jump(-policy.playback.jumpS), quiet), toggle,
      button(`+${policy.playback.jumpS} s`, () => on.jump(policy.playback.jumpS), quiet),
      button('⏭', () => on.seek(Infinity), { ...quiet, attrs: { 'aria-label': 'to the end' } }), line.root, time, speed.root));
  let playing = false, span = 0;
  return {
    root,
    /** a run is open: its title, its machine, its length (s) */
    open(n, k, T) {
      span = T;
      put(name, n);
      put(kind, k);
      kind.dataset.kind = k;
      line.span(0, T);
      this.at(0);
      this.playing(false);
      root.hidden = false;
    },
    close() {
      root.hidden = true;
    },
    /** the time shown (s) */
    at(t) {
      line.set(t);
      put(time, `${clock(t)} / ${clock(span)}`);
    },
    playing(on) {
      playing = on;
      put(toggle, on ? 'Pause' : 'Play');
    },
  };
}
