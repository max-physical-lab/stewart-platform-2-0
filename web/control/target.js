// The Target's decisions (control/pose.js), the one owner of them: what the
// target is, what the ghost shows, which pose the host is asked about. No
// IK in the browser (CLAUDE.md rule 6): whether a pose closes is the host's
// answer (POST /api/place, host/place.py), unless the pose is sure (wall.js:
// one axis off the walls' target, inside its fresh interval: certified).
//
// State: the latest input P (the sliders' pose) and its verdict; the target
// (good: the newest pose sure or closed) and its verdict; lastOk, the newest
// closed pose the target passed through (a sure input, the target, or a newer
// input that took it: its legs; the next question's `from`; where a refused
// target goes back to — never a pose the target never reached); at most one
// question in flight, at most one every GAP_MS (≤ 30 Hz), always about the
// pose shown that has no verdict yet (so a question dropped or overtaken is
// asked again; a refused or unanswered one is not: no loops). Verdicts last
// until the host reconnects (forget(): the session may be new) or a slider
// mode is entered (redraw(): forgotten, the target asked anew). A verdict is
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
// last pose that closed: onTarget(…, {back}), settled anew).
//
// Streaming (Stream mode), derived the same way, in one place (tell()): the
// page leads while the target's input is newer than the newest input the host
// already had (hostN: an adopted one, the host's own target; a sent one, the
// drag's, streamed by the drag; the mode entered, the host's standing). Told
// is the pose the host is known to be heading to (what this page streamed, or
// that newest input's). Leading with the target not told: stream it, told.
// Nothing else streams: an older input closing late never leads, a target
// taken while another led is sent once the user's input leads again. Pure: the question, the clock and the timer are
// injected (tests/control_target.test.mjs: invariants over random event orders).
import { outOfReach } from './status.js';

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

// The note a verdict of the latest input leaves ('' none); held: the target is not that input. A refusal is the one
// out-of-reach format (status.js outOfReach), as the motion space's own refusal is.
export function noteOf(v, held = true) {
  const tail = held ? ' · the target stays at the last reachable pose' : '';
  if (v?.refused) return `${outOfReach(v.why ?? `leg ${v.failed.join(', ')}`)}${tail}`;
  if (v?.noAnswer) return `the host did not answer: ${v.error}${held ? tail : ' · its legs are not drawn'}`;
  return '';
}

// start: the target at first (home); place(body, signal): the host's /api/place;
// onTarget(good, {adopted, back}) when the target changes or changes owner (adopted: the host's own; back: a
// refusal sent it back); onStream(pose) -> sent (false: not now, e.g. paused) in Stream; onShow({plate, legs}) when what
// the ghost shows changes; onNote(text) when the latest input's note changes;
// onDecided() after any change once the latest input is decided (sure, or answered).
export function makeTarget({ start, place, onTarget = (..._a) => {}, onStream = (..._a) => false, onShow = (..._a) => {}, onNote = (..._a) => {},
  onDecided = (..._a) => {}, now = () => performance.now(), later = setTimeout,
  deadline = () => AbortSignal.timeout(TIMEOUT_MS) }) {
  let n = 0;
  let good = [...start], at = 0, vGood = null; // the target, its input's number, its verdict
  let goodAdopted = false; // whose the target is: the host's own (adopted) or the user's
  let P = { pose: [...start], n: 0, sure: true, adopted: false, sent: false, held: null }, vP = null; // the latest input
  let lastOk = null; // {pose, joints, adopted (whose that pose was)}
  let lastV = null; // {n, v}: the verdict on the most recent input answered (or sure, or back on the closed target)
  let active = false, flying = null, sentAt = -Infinity, timer = null;
  let streams = false, hostN = 0, told = null; // Stream mode; the newest input the host had; where it heads
  let recent = []; // the inputs newer than the target (answered(): an answer is the newest one's on its pose)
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
    if (!vP.ok && !vGood) return { pose: good, n: at, adopted: goodAdopted, target: true };
    return null;
  }
  const decided = () => at === P.n || vP !== null;

  function take(pose, m, v, how) {
    const moved = !same(pose, good), owner = goodAdopted !== !!how.adopted;
    good = [...pose];
    at = m;
    goodAdopted = !!how.adopted;
    vGood = v ?? (moved ? null : vGood); // the same pose again keeps its verdict
    // told when it moves or changes owner (the user taking over the host's pose: hosts off)
    if (moved || owner) onTarget([...good], { adopted: !!how.adopted, back: !!how.back });
  }

  function answered(q0, r) {
    // an answer about a pose is the newest input's on it (an older input's question on that pose still in flight
    // when the user came back to it): its verdict, taken as that input — newer than what the host was sent
    // between them (a drag's, the host's own), so the page leads (tell); whose it is, that input's
    const newest = recent.findLast((x) => x.n > q0.n && same(x.pose, q0.pose));
    const q = newest ? { ...q0, n: newest.n, sure: newest.sure, adopted: newest.adopted, sent: newest.sent } : q0;
    if (!lastV || q.n >= lastV.n) lastV = { n: q.n, v: r };
    if (q.n === P.n) vP = r;
    if (r.ok && q.n > at) take(q.pose, q.n, r, q);
    else if (q0.n === at || q.n === at) {
      // back to the last closed, owned as it was (hosts); streamed as any target is (tell)
      if (r.refused && lastOk) take(lastOk.pose, at, { ok: true, joints: lastOk.joints }, { adopted: lastOk.adopted, back: true });
      else vGood = r;
    }
    // after the target's move: the target was (or is) there; owned as the target is when it is that pose
    if (r.ok && (q.n >= at || q.sure || q.target || same(q.pose, good))) {
      lastOk = { pose: q.pose, joints: r.joints, adopted: same(q.pose, good) ? goodAdopted : q.owner ?? !!q.adopted };
    }
  }

  function send(q) {
    // asked while it is the target's pose: the target passed there (whoever's input asks), owned as the target is
    const at0 = same(q.pose, good), owner = at0 ? goodAdopted : !!q.adopted;
    const ctrl = new AbortController(), my = { ...q, pose: [...q.pose], ctrl, target: q.target || at0, owner };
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
  function forget() { drop(); vP = vGood = lastOk = lastV = null; recent = []; }

  const leads = () => streams && at > hostN;
  // Stream: the target, once, while the page leads (its input newer than the host's newest) and it is not told
  function tell() {
    if (leads() && !(told && same(good, told)) && onStream([...good])) told = [...good];
  }
  function update() {
    pump(); // first: a question now in flight lets a sure pose's legs trail
    if (active) {
      const v = view();
      if (!shown || v.plate !== shown.plate || v.legs !== shown.legs) onShow(shown = v);
    }
    const text = noteOf(vP ?? P.held, !same(good, P.pose));
    if (text !== note) onNote(note = text);
    if (decided()) onDecided();
    tell();
  }

  const standing = () => ({ ok: at === P.n && same(good, P.pose), pending: at !== P.n && vP === null });
  return {
    // the sliders' pose: sure (wall.js), adopted (the host's own target), sent (the caller sent it to the
    // host itself: a dragged plate in Stream). -> {ok: it is the target now, pending: the host's answer decides}
    input(pose, { sure = false, adopted = false, sent = false } = {}) {
      if (same(pose, P.pose) && (!sure || P.sure)) return standing();
      const known = same(pose, good) && !!vGood?.ok; // back on the target that closed: it is this input
      const held = !sure && !adopted && !known && lastV && !lastV.v.ok ? lastV.v : null;
      P = { pose: [...pose], n: ++n, sure, adopted, sent, held };
      recent = recent.filter((x) => x.n > at).concat(P); // newer than the target: what an answer may be about
      if (adopted || sent) { hostN = P.n; told = [...pose]; } // the host's own target, or the drag's (streamed)
      vP = known ? vGood : null;
      if (sure || known) lastV = { n: P.n, v: known ? vGood : SURE };
      if (sure || known) take(P.pose, P.n, null, P);
      update();
      return standing();
    },
    // a slider mode entered: the target shown and asked anew
    redraw() {
      active = true;
      forget();
      P = { pose: [...good], n: ++n, sure: true, adopted: goodAdopted, sent: false, held: null }; // whose it is
      at = hostN = P.n; // entering a mode moves nothing: the page leads from the user's next input
      shown = null;
      update();
    },
    idle() { active = false; drop(); }, // the mode left the sliders: no question, nothing shown
    streaming(on) { streams = on; tell(); }, // Stream mode or not
    leads, // Stream and the user's input newer than any the host has (tell() streams it when it can)
    retell() { told = null; tell(); }, // where the host heads is unknown again (a resume, a restart): told anew
    forget, // the host (re)connected: every verdict forgotten (asked anew on the next redraw or input)
    decided,
    target: () => [...good],
    state: () => ({ P: { ...P }, vP, good: [...good], at, vGood, lastOk, lastV, flying: !!flying, waiting: timer !== null,
      active, hostN, told }),
  };
}
