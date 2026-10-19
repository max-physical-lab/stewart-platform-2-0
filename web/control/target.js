// The Target's decisions (control/pose.js), the one owner of them: what the
// target is, what the ghost shows, which pose the host is asked about. No
// IK in the browser (CLAUDE.md rule 6): whether a pose closes is the host's
// answer (POST /api/place, host/place.py), unless the pose is sure (wall.js:
// one axis off the walls' target, inside its fresh interval: certified).
//
// State: the latest input P (the sliders' pose) and its verdict; the target
// (good: the newest pose sure or closed) and its verdict; lastOk, the newest
// answer that closed (its legs; the next question's `from`); at most one
// question in flight, at most one every GAP_MS (≤ 30 Hz), always about the
// pose shown that has no verdict yet (so a question dropped or overtaken is
// asked again; a refused or unanswered one is not: no loops). A verdict is
// {ok, joints} | {refused, failed, why} | {noAnswer, error}; no answer is
// never a refusal.
//
// What is shown (onShow {plate, legs}) is a function of that state:
//   the plate at P, unless P was refused or got no answer: then at the target;
//   the legs: that pose's own if it closed; else the last that closed while
//   the pose is sure (or the host's own target, adopted) and a question is
//   in flight or due (they trail by one answer); else none.
// The target changes on a sure input (at once), on an answer that closes a
// pose newer than it, and on a refusal of the target itself (back to the
// last pose that closed). Pure: the question, the clock and the timer are
// injected (tests/control_target.test.mjs: invariants over random event orders).
export const GAP_MS = 1000 / 30;
export const TIMEOUT_MS = 5000; // a question's deadline, both its tries

const same = (a, b) => a.length === b.length && a.every((x, k) => Math.abs(x - b[k]) < 1e-9);
const noAnswer = (e) => ({ noAnswer: true,
  error: e?.name === 'TimeoutError' ? `none in ${TIMEOUT_MS / 1000} s` : (e?.message ?? String(e)) });

// One question about `pose`: from the last pose that closed (its branch); if
// that way is refused, from pose 0 (as rig.js and the host's report). A
// refusal stays one if the try from pose 0 gets no answer.
// place(body, signal) -> Promise(the host's {ok, joints, failed, why}), rejects when it cannot answer.
export async function question(place, pose, from, signal) {
  let first;
  try { first = await place(from ? { pose, from } : { pose }, signal); } catch (e) { return noAnswer(e); }
  if (first.ok) return { ok: true, joints: first.joints };
  const refused = { refused: true, failed: first.failed ?? [], why: first.why ?? null };
  if (!from) return refused;
  try {
    const again = await place({ pose }, signal);
    return again.ok ? { ok: true, joints: again.joints } : refused;
  } catch { return refused; }
}

// The note a verdict of the latest input leaves ('' none).
export function noteOf(v) {
  if (v?.refused) return `unreachable: ${v.why ?? `leg ${v.failed.join(', ')}`} · the target stays at the last reachable pose`;
  if (v?.noAnswer) return `the host did not answer: ${v.error} · the target stays at the last reachable pose`;
  return '';
}

// start: the target at first (home); place(body, signal): the host's /api/place;
// onTarget(good, {adopted}) when the target changes; onShow({plate, legs}) when what
// the ghost shows changes; onNote(text) when the latest input's note changes;
// onDecided() after any change once the latest input is decided (sure, or answered).
export function makeTarget({ start, place, onTarget = () => {}, onShow = () => {}, onNote = () => {},
  onDecided = () => {}, now = () => performance.now(), later = setTimeout,
  deadline = () => AbortSignal.timeout(TIMEOUT_MS) }) {
  let n = 0;
  let good = [...start], at = 0, vGood = null; // the target, its input's number, its verdict
  let P = { pose: [...start], n: 0, sure: true, adopted: false }, vP = null; // the latest input
  let lastOk = null; // {pose, joints}
  let active = false, flying = null, sentAt = -Infinity, timer = null;
  let shown = null, note = '';

  function view() {
    const back = vP !== null && !vP.ok; // P refused or unanswered: the target
    const plate = back ? good : P.pose, v = back ? vGood : vP;
    const trails = back || P.sure || P.adopted; // the target is sure or closed
    const asking = flying !== null || timer !== null; // a question in flight, or due once the gap has passed
    return { plate, legs: v?.ok ? v.joints : (!v && trails && asking && lastOk ? lastOk.joints : null) };
  }
  // the pose shown with no verdict: P, or the target shown in its place
  function need() {
    if (!vP) return P;
    if (!vP.ok && !vGood) return { pose: good, n: at, adopted: false };
    return null;
  }
  const decided = () => at === P.n || vP !== null;

  function take(pose, m, v, adopted) {
    const moved = !same(pose, good);
    good = [...pose];
    at = m;
    vGood = v;
    if (moved) onTarget([...good], { adopted });
  }

  function answered(q, r) {
    if (r.ok) lastOk = { pose: q.pose, joints: r.joints };
    if (q.n === P.n) vP = r;
    if (r.ok && q.n > at) take(q.pose, q.n, r, q.adopted);
    else if (q.n === at) {
      if (r.refused && lastOk) take(lastOk.pose, at, { ok: true, joints: lastOk.joints }, false); // back to the last closed
      else vGood = r;
    }
  }

  function send(q) {
    const ctrl = new AbortController(), my = { ...q, pose: [...q.pose], ctrl };
    flying = my;
    sentAt = now();
    const from = lastOk && { pose: lastOk.pose, joints: lastOk.joints };
    question(place, my.pose, from, AbortSignal.any([deadline(), ctrl.signal])).then((r) => {
      if (flying !== my) return; // dropped (the mode left the sliders, or a redraw): it counts for nothing
      flying = null;
      answered(my, r);
      update();
    });
  }
  function pump() {
    if (!active || flying || timer !== null) return;
    const q = need();
    if (!q) return;
    const wait = sentAt + GAP_MS - now();
    if (wait > 0) timer = later(() => { timer = null; update(); }, wait);
    else send(q);
  }
  function drop() {
    if (flying) flying.ctrl.abort();
    flying = null;
  }

  function update() {
    pump(); // first: a question now in flight lets a sure pose's legs trail
    if (active) {
      const v = view();
      if (!shown || v.plate !== shown.plate || v.legs !== shown.legs) onShow(shown = v);
    }
    const text = noteOf(vP);
    if (text !== note) onNote(note = text);
    if (decided()) onDecided();
  }

  return {
    // the sliders' pose: sure (wall.js), adopted (the host's own target)
    input(pose, { sure = false, adopted = false } = {}) {
      if (same(pose, P.pose) && (!sure || P.sure)) return;
      P = { pose: [...pose], n: ++n, sure, adopted };
      vP = null;
      if (sure) take(P.pose, P.n, null, adopted);
      update();
    },
    // a slider mode entered: the target shown and asked anew where it has no verdict
    redraw() {
      active = true;
      drop();
      P = { pose: [...good], n: ++n, sure: true, adopted: false };
      at = P.n;
      vP = vGood;
      shown = null;
      update();
    },
    idle() { active = false; drop(); }, // the mode left the sliders: no question, nothing shown
    decided,
    target: () => [...good],
    state: () => ({ P: { ...P }, vP, good: [...good], at, vGood, lastOk, flying: !!flying, waiting: timer !== null, active }),
  };
}
