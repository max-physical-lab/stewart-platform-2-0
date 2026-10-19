// The Target's decisions (control/pose.js), the one owner of them: what the
// target is, what the ghost shows, which pose the host is asked about. No
// IK in the browser (CLAUDE.md rule 6): whether a pose closes is the host's
// answer (POST /api/place, host/place.py), unless the pose is sure (wall.js:
// one axis off the walls' target, inside its fresh interval: certified).
//
// State: the latest input P (the sliders' pose) and its verdict; the target
// (good: the newest pose sure or closed) and its verdict; lastOk, the newest
// answer that closed on the target or a newer input (its legs; the next
// question's `from`; where a refused target goes back to); at most one
// question in flight, at most one every GAP_MS (≤ 30 Hz), always about the
// pose shown that has no verdict yet (so a question dropped or overtaken is
// asked again; a refused or unanswered one is not: no loops). Verdicts last
// until a slider mode is entered (main.js: also on every reconnect, the
// session may be new): then all are forgotten and the target asked anew. A verdict is
// {ok, joints} | {refused, failed, why} | {noAnswer, error}; no answer is
// never a refusal.
//
// What is shown (onShow {plate, legs}) is a function of that state:
//   the plate at P, unless P was refused or got no answer, or P is unsure,
//   unanswered and was input while the most recent verdict on an input was
//   not ok (P.held, decided as it comes: a late answer on an older input
//   does not move it): then at the target, with that verdict's note. So past
//   the reach the plate and the note stay put until an input closes; sure,
//   adopted and closed inputs show at once and count as ok;
//   the legs: that pose's own if it closed; else, while it has no verdict
//   (so it is in flight or due: need()), the last that closed if the pose is
//   sure (or the host's own target, adopted): they trail by one answer; else none.
// The target changes on a sure input (at once), on an answer that closes a
// pose newer than it, and on a refusal of the target itself (back to the
// last pose that closed: onTarget(…, {back}), settled anew). Pure: the question, the clock and the timer are
// injected (tests/control_target.test.mjs: invariants over random event orders).
export const GAP_MS = 1000 / 30;
export const TIMEOUT_MS = 5000; // a question's deadline, both its tries

const SURE = { ok: true }; // a sure input's standing until its answer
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
  if (first?.ok) return { ok: true, joints: first.joints };
  const refused = { refused: true, failed: first?.failed ?? [], why: first?.why ?? null };
  if (!from) return refused;
  try {
    const again = await place({ pose }, signal);
    return again?.ok ? { ok: true, joints: again.joints } : refused;
  } catch { return refused; }
}

// The note a verdict of the latest input leaves ('' none); held: the target is not that input.
export function noteOf(v, held = true) {
  const tail = held ? ' · the target stays at the last reachable pose' : '';
  if (v?.refused) return `unreachable: ${v.why ?? `leg ${v.failed.join(', ')}`}${tail}`;
  if (v?.noAnswer) return `the host did not answer: ${v.error}${held ? tail : ' · its legs are not drawn'}`;
  return '';
}

// start: the target at first (home); place(body, signal): the host's /api/place;
// onTarget(good, {adopted, back}) when the target changes (back: a refusal sent it back); onShow({plate, legs}) when what
// the ghost shows changes; onNote(text) when the latest input's note changes;
// onDecided() after any change once the latest input is decided (sure, or answered).
export function makeTarget({ start, place, onTarget = () => {}, onShow = () => {}, onNote = () => {},
  onDecided = () => {}, now = () => performance.now(), later = setTimeout,
  deadline = () => AbortSignal.timeout(TIMEOUT_MS) }) {
  let n = 0;
  let good = [...start], at = 0, vGood = null; // the target, its input's number, its verdict
  let P = { pose: [...start], n: 0, sure: true, adopted: false, held: null }, vP = null; // the latest input
  let lastOk = null; // {pose, joints}
  let lastV = null; // {n, v}: the verdict on the most recent input answered (or sure, or back on the closed target)
  let active = false, flying = null, sentAt = -Infinity, timer = null;
  let shown = null, note = '';

  function view() {
    const back = vP !== null ? !vP.ok : P.held !== null; // P refused or unanswered, or held: the target
    const plate = back ? good : P.pose, v = back ? vGood : vP;
    const trails = back || P.sure || P.adopted; // the target is sure or closed
    return { plate, legs: v?.ok ? v.joints : (!v && trails && lastOk ? lastOk.joints : null) };
  }
  // the pose shown with no verdict: P, or the target shown in its place
  function need() {
    if (!vP) return P;
    if (!vP.ok && !vGood) return { pose: good, n: at, adopted: false };
    return null;
  }
  const decided = () => at === P.n || vP !== null;

  function take(pose, m, v, adopted, back = false) {
    const moved = !same(pose, good);
    good = [...pose];
    at = m;
    vGood = v ?? (moved ? null : vGood); // the same pose again keeps its verdict
    if (moved) onTarget([...good], { adopted, back });
  }

  function answered(q, r) {
    if (!lastV || q.n >= lastV.n) lastV = { n: q.n, v: r };
    if (r.ok && q.n >= at) lastOk = { pose: q.pose, joints: r.joints }; // not an input the target has passed
    if (q.n === P.n) vP = r;
    if (r.ok && q.n > at) take(q.pose, q.n, r, q.adopted);
    else if (q.n === at) {
      // back to the last closed (not the user's to send while the host's own target is the input)
      if (r.refused && lastOk) take(lastOk.pose, at, { ok: true, joints: lastOk.joints }, P.adopted, true);
      else vGood = r;
    }
  }

  function send(q) {
    const ctrl = new AbortController(), my = { ...q, pose: [...q.pose], ctrl };
    const signal = AbortSignal.any([deadline(), ctrl.signal]); // before flying: a throw here leaves nothing stuck
    flying = my;
    sentAt = now();
    const from = lastOk && { pose: lastOk.pose, joints: lastOk.joints };
    question(place, my.pose, from, signal).then((r) => {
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
  function forget() { drop(); vP = vGood = lastOk = lastV = null; }

  function update() {
    pump(); // first: a question now in flight lets a sure pose's legs trail
    if (active) {
      const v = view();
      if (!shown || v.plate !== shown.plate || v.legs !== shown.legs) onShow(shown = v);
    }
    const text = noteOf(vP ?? P.held, !same(good, P.pose));
    if (text !== note) onNote(note = text);
    if (decided()) onDecided();
  }

  return {
    // the sliders' pose: sure (wall.js), adopted (the host's own target)
    input(pose, { sure = false, adopted = false } = {}) {
      if (same(pose, P.pose) && (!sure || P.sure)) return;
      const known = same(pose, good) && !!vGood?.ok; // back on the target that closed: it is this input
      const held = !sure && !adopted && !known && lastV && !lastV.v.ok ? lastV.v : null;
      P = { pose: [...pose], n: ++n, sure, adopted, held };
      vP = known ? vGood : null;
      if (sure || known) lastV = { n: P.n, v: known ? vGood : SURE };
      if (sure || known) take(P.pose, P.n, null, adopted);
      update();
    },
    // a slider mode entered: the target shown and asked anew
    redraw() {
      active = true;
      forget();
      P = { pose: [...good], n: ++n, sure: true, adopted: false, held: null };
      at = P.n;
      shown = null;
      update();
    },
    idle() { active = false; drop(); }, // the mode left the sliders: no question, nothing shown
    decided,
    target: () => [...good],
    state: () => ({ P: { ...P }, vP, good: [...good], at, vGood, lastOk, lastV, flying: !!flying, waiting: timer !== null, active }),
  };
}
