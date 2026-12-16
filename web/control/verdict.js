// The verdict protocol (target.js's): one question to the host about a pose (POST /api/place), its answer, and the note a verdict
// leaves. No state and no clock here: target.js holds what the answers mean. A verdict is {ok, joints} | {refused, failed, why} |
// {noAnswer, error}; no answer is never a refusal.
import { policy } from './policy.js';
import { outOfReach } from './status.js';

export const SURE = { ok: true }; // a sure input's standing until its answer
export const same = (a, b) => a.length === b.length && a.every((x, k) => Math.abs(x - b[k]) < 1e-9);
const noAnswer = (e) => ({ noAnswer: true,
  error: e?.name === 'TimeoutError' ? `none in ${policy.verdict.timeout / 1000} s` : (e?.message ?? String(e)) });

// One question about `pose`: from the last pose that closed (its branch); if
// that way is refused, from pose 0 (as rig.js and the host's report). A
// refusal stays one if the try from pose 0 gets no answer.
// place(body, signal) -> Promise(the host's {ok, joints, failed, why}), rejects when it cannot answer.
export async function question(place, pose, from, signal) {
  let first;
  try {
    first = await place(from ? { pose, from } : { pose }, signal);
  } catch (e) {
    return noAnswer(e);
  }
  if (first?.ok)
    return { ok: true, joints: first.joints };
  const refused = { refused: true, failed: first?.failed ?? [], why: first?.why ?? null };
  if (!from)
    return refused;
  try {
    const again = await place({ pose }, signal);
    return again?.ok ? { ok: true, joints: again.joints } : refused;
  } catch {
    return refused;
  }
}

// The note a verdict of the latest input leaves ('' none); held: the target is not that input. A refusal is the one
// out-of-reach format (status.js outOfReach), as the motion space's own refusal is.
export function noteOf(v, held = true) {
  const tail = held ? ' · the target stays at the last reachable pose' : '';
  if (v?.refused)
    return `${outOfReach(v.why ?? `leg ${v.failed.join(', ')}`)}${tail}`;
  if (v?.noAnswer)
    return `the host did not answer: ${v.error}${held ? tail : ' · its legs are not drawn'}`;
  return '';
}

