// Stream's one knob (Stream mode, on the Target window's last row: pose.js tail): how tightly the machine follows the target, the
// stream filter's bandwidth ω (rad/s, host/rules/streamband.py). Higher: less lag (a ramp trails by 2/ω s), and more of the page's
// send cadence passes into the commanded acceleration (#390: its ripple grows as ω²). Sent with every Stream target; the host takes it
// from that target on (a change of the knob tells the target again: changed()). Its range and default are the stream row's
// (hello.verbs bounds and defaults, the host's one copy): the slider is built when the hello brings them, on a log track.
import { slider, logScale } from 'hwc/ui/index.js';
import { el } from './ui.js';
import { rowBounds, rowDefault, rowOf } from './verbmsg.js';

// changed(): the knob was let go at a new value (the page tells the host the target again, with it)
export function followPanel({ changed }) {
  let knob = null;
  const box = el('label', { class: 'follow', hidden: true });
  return {
    tail: [box],
    // the stream row's range and default, once the hello has the rows (a later hello re-spans and keeps the value)
    hello() {
      const row = rowOf('stream'), b = rowBounds(row, 'omega'), d = rowDefault(row, 'omega');
      if (!b)
        return;
      if (knob) {
        knob.span(b[0], b[1]);
        return;
      }
      knob = slider({ label: { text: 'follow', hidden: true }, unit: 'rad/s', min: b[0], max: b[1], value: d ?? b[0], scale: logScale, precision: 0,
        readout: 'output', format: (v) => `ω ${v}`, onInput: null, onChange: () => changed() });
      knob.retitle('follow: how tightly the machine follows the target (the stream filter\'s bandwidth). Higher: less lag, more of the page\'s steps felt');
      box.append(knob.range, knob.num);
    },
    // the stream message's omega (none before the hello: the row's default fills it)
    arg: () => (knob ? { omega: knob.get() } : {}),
    // Stream mode shown or not (main.js setMode)
    show: (on) => {
      box.hidden = !on;
    },
  };
}
