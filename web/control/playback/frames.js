// A recording's frames, as the host builds them (host/served/playframe.py, sp2.playframes/1: the run's own time, the envelope of a live frame): read
// once per run from the hub that holds it. The player (hw-console's replay player: hwc player module) steps through them by time; each is handed to the page's own bus.
import { policy } from '../policy.js';
import { num } from '../ui.js';

const SCHEMA = 'sp2.playframes/1';
export const SPEEDS = policy.playback.speeds;

/** the frames of run `name` on the hub at `origin` ('' = this page's own): the host's document; the host's own words when it refuses (another machine's run, no such run) */
export async function loadFrames(origin, name) {
  const res = await fetch(`${origin}/api/runs/${encodeURIComponent(name)}/frames`);
  const body = await res.json().catch(() => null);
  if (!res.ok)
    throw new Error(body?.message ?? `the host answered ${res.status}`);
  if (body?.schema !== SCHEMA || !Array.isArray(body.frames) || !body.frames.length)
    throw new Error(`${name}: not a recording's frames (${SCHEMA})`);
  return body;
}

/** the player's run (hwc.run/1's shape: t, q, base per sample) over the frames; each sample is one frame, `i` of the player's state is its index */
export const runOf = (doc) => ({ t: doc.frames.map((f) => f.t), q: doc.frames.map((f) => f.q), base: doc.frames.map((f) => f.base), extra: {} });

/** the frames a seek to sample `i` refills the time charts with: the ones within `span` s before it, thinned to at most `max` (the last one is `i` itself, drawn by the player) */
export function history(doc, i, span, max = policy.playback.backfill) {
  const t = doc.frames[i].t;
  let lo = i;
  while (lo > 0 && t - doc.frames[lo - 1].t <= span)
    lo -= 1;
  const stride = Math.max(1, Math.ceil((i - lo) / max));
  const out = [];
  for (let k = lo; k < i; k += stride)
    out.push(doc.frames[k]);
  return out;
}

/** `m:ss.s` of a time in s */
export const clock = (s) => `${Math.floor(s / 60)}:${num(s % 60, 1).padStart(4, '0')}`;
