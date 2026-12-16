// The control page's own builders: the tag helper (the data-verb / data-widget parity hook), the settled and shut transitions,
// and the band slider (the Target sliders' walls, band.js). Every other builder is hwc's ui kit (hwc/web/ui/index.js), re-exported
// here so the panels keep importing them from this file.
// Busy (hwc busy.js): a command that asks (inflight) paints its control busy through busyAnnounce(node, text, name), which also says the
// start and the end once each on the page's status region. A busy control swallows its clicks until its ask resolves: a frame shows the
// command, a refusal ends it, or the policy wait lapses (a Run: planning, 120 s; a power press: 2 s). So a second Run with other values while the first asks is not
// sent. Intended: one Run asks at a time, and the first Run's answer is the one the page shows. The swallow is bounded by that wait.
// A reboot leg's busy is its own (each leg asks on its own key). busy text wins over an owner's edit of the control's text (hwc busy.js contract).
import { setVar } from './style.js';
import { slider as kitSlider } from 'hwc/ui/index.js';
import { background, clamp } from './band.js';

export * from 'hwc/ui/index.js';

// the control's verb (`type.action`) and widget (the row's `widget`), on the element (the GUI half of the parity hook;
// tests/control_verbs.test.mjs reads these literals, so both are written out at the call)
export function tag(node, verb, widget) {
  node.setAttribute('data-verb', verb);
  node.setAttribute('data-widget', widget);
  return node;
}

// Apply a change without its transitions (hwc/web/look/components.css .settling): a
// state restored at load appears as it is instead of playing its fold. The
// style is flushed inside, so the change is already in place when the
// transitions return (frame-independent: a hidden tab draws no frames).
export function settled(apply) {
  const html = document.documentElement;
  html.classList.add('settling');
  try {
    apply();
    void html.offsetHeight;
  } finally {
    html.classList.remove('settling');
  }
}

// Open or shut a .fold region (hwc/web/look/components.css): it animates; shut, it is
// inert (no focus, no clicks) at once, though it stays visible while closing.
export function shut(region, closed) {
  region.classList.toggle('shut', closed);
  region.inert = closed;
}

// The kit's slider with the host's walls. band({lo, hi}, soft) | band(null): the wall the value stays inside (band.js: a drag
// or a typed value is clamped to it, the track painted: hatched past it, amber near it; the box keeps the text typed until
// change or blur, the thumb and onInput take the walled value); stale(on): the band shown is for another target (dimmed until
// a new one, and not clamped to: the walk stops at the wall instead). span(min, max): the track's ends anew; the value is kept,
// beyond the new ends too (overflow: true; the thumb sits at the nearer end). The track's ends bound the thumb only: a value
// beyond them (set(), a typed value) is kept, the wall alone clamps it. min === max is a zero-width track: no band to paint.
export function slider({ label, unit, min, max, step, value = 0, onInput, onChange = undefined }) {
  let wall = null, soft = 0, old = false; // the value's band in effect, its soft zone, stale
  let lo = min, hi = max; // the track's ends, which band.js paints against
  // no step to the kit: its grid would snap every set() and drag to multiples of step, a visible change; the step stays the range's
  // and the box's own (the arrow keys and the spinner), as it was
  const k = kitSlider({ label, unit, min, max, value, onInput, onChange, overflow: true,
    limit: (x) => clamp(x, old ? null : wall) });
  if (step != null) {
    k.range.setAttribute('step', String(step));
    k.num?.setAttribute('step', String(step));
  }
  const paintBand = () => (lo === hi
    ? setVar(k.range, '--band-bg', null)
    : setVar(k.range, '--band-bg', background(wall, lo, hi, soft)));
  return { ...k,
    band(b, s = 0) {
      wall = b;
      soft = s;
      old = false;
      k.range.classList.toggle('banded', !!b);
      k.range.classList.remove('stale');
      if (b)
        paintBand();
      else setVar(k.range, '--band-bg', null);
    },
    // span no longer clamps the value into the new ends: overflow keeps it (the thumb sits at the nearer end); pose.js re-places the value right after
    span(a, b) {
      k.span(a, b); // first: a refused span (lo above hi) throws with both the kit and this wrapper unchanged
      lo = a;
      hi = b;
      if (wall)
        paintBand();
    },
    stale(on) {
      old = on;
      k.range.classList.toggle('stale', on && !!wall);
    } };
}
