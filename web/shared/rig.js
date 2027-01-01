// This machine's handle on the drawn robot (hwc's attachRobot over rig JSON read by the v1 adapter): a pose with its
// joint vector (frames, recorded runs), or a pose the host solves for (setPose: POST /api/place, host/rules/place.py).
// No IK in the browser (CLAUDE.md rule 6): the forward chain is composed from the joints (hwc's tree FK).
import { ask } from './inspect.js';
import { DEG_PER_RAD } from 'hwc/shared/units.js';

// drawn: hwc's attachRobot result (boot.js passes it); rig: rig JSON as loaded
export function attachRig(drawn) {
  // The machine at `pose` with its joints (6×6 rad, the host's): drawn as it is.
  let last = null, asked = 0; // last: {pose, joints} drawn, where the next setPose walks from
  function draw(pose, joints) {
    drawn.place(joints.flat(), { pose });
    last = { pose: [...pose], joints };
  }
  // Drawn now: an answer still out (setPose) is for another pose, not drawn over it.
  const place = (pose, joints) => {
    asked++;
    draw(pose, joints);
  };
  const show = (state) => {
    asked++;
    drawn.show(state);
  }; // a state the host placed (a joint turned alone)

  // Pose -> the host's IK from the last drawn (its branch: host/rules/place.py
  // `from`; if the way from there fails, from pose 0, as the host's report
  // solves it), drawn if it closes. Resolves { ok, crankDeg (the answer's; if
  // none closes, those drawn when it was asked: null before anything was), failed, why (the
  // way from the last drawn's, if both fail) }; an answer overtaken by a later
  // setPose, place or show is not drawn (stale: true; not retried from pose 0).
  async function setPose(pose) {
    const my = ++asked, from = last;
    const first = await ask('place', from ? { pose, from } : { pose });
    const r = first.ok || !from || my !== asked ? first : await ask('place', { pose });
    const stale = my !== asked;
    if (r.ok && !stale)
      draw(pose, r.joints);
    const shown = r.ok ? r.joints : from?.joints;
    return { ok: r.ok, crankDeg: shown ? shown.map((q) => +(q[0] * DEG_PER_RAD).toFixed(3)) : null,
      failed: r.ok ? [] : first.failed, why: r.ok ? null : first.why, ...(stale ? { stale } : {}) };
  }

  return { setPose, place, applyState: show, last: () => last, batches: drawn.batches };
}
