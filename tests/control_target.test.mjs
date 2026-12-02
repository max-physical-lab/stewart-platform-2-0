// The Target's decisions (web/control/target.js) against a model of the host,
// over seeded random orders of events — inputs (sure, unsure, adopted),
// answers (closes, refused, no answer in time, network error), time passing,
// the mode leaving and re-entering the sliders, reconnects (walls lost, the
// host's reach may change: its answers are forgotten, the mode set again) —
// with the invariants checked after every event (fixed cases:
// control_target_cases.test.mjs):
//   (a) legs shown are a closed pose's: the plate's own, or (while a question
//       is in flight or due) those of the newest answer that closed on a pose
//       the target passed through (a sure input, the target, one that took it);
//   (b) at quiescence the plate is the target, legs shown iff the target closed;
//   (c) at quiescence nothing shown is unanswered, and the note is the latest
//       input's verdict ("did not answer" iff it got none);
//   (d) at most one question to the host in flight;
//   (e) the target changes only on a sure input (to it) or an answer that
//       closes (to that pose), a refusal of it sending it back to the last
//       that closed; at quiescence it is never a refused pose (once any closed).
//   (f) no flicker past the reach, read from what is drawn and what the host
//       said (not target.js's own state): between two answers that close an
//       input (not the target's own; or a sure input, an input back on the
//       target, a mode entered) the plate leaves the target for an unsure input
//       at most once; an answer moves the plate off an unsure input's pose only
//       if it is about that pose; while no answer since such a reset was
//       anything but closing, an unsure input is drawn at once (it follows);
//       and an input that leaves the plate on the target keeps its note.
//   (g) Stream's sends reconcile with the world: each send is the pose of a
//       user input newer than the newest the host had (an adopted or sent
//       input, a mode entered) — nothing older is ever streamed; and at
//       quiescence, when the target is such a user input's pose, the host is
//       heading to it (the last streamed, adopted or sent pose).
import assert from 'node:assert/strict';
import test from 'node:test';
import { noteOf } from '../web/control/verdict.js';
import { J, closes, flush, key, legsOf, reach, reply, rng, world } from './control_target_world.mjs';

// (f) over the drawn plate and note: f = {plate, note, input, out, bad} carried between events
function flicker(w, ev, before, s, f) {
  const plate = w.shown ? key(w.shown.plate) : null, was = f.plate, wasNote = f.note;
  f.plate = plate;
  f.note = w.note;
  // the sliders' pose again is no new input (target.js ignores it; so does a sure one on a sure pose)
  if (ev.kind === 'input' && key(ev.pose) === key(before.P.pose) && (!ev.sure || before.P.sure)) return;
  if (ev.kind === 'input') f.input = ev;
  if (['redraw', 'idle', 'reconnect'].includes(ev.kind)) { f.out = 0; f.bad = false; return; }
  if (!s.active) return;
  const closing = ev.kind === 'answer' && ev.how === 'host' && closes(ev.pose);
  if (ev.kind === 'input' && ev.sure) f.bad = false;
  if ((closing && key(ev.pose) !== key(before.good))
    || (ev.kind === 'input' && (ev.sure || ev.adopted || key(ev.pose) === key(before.good)))) { f.out = 0; return; }
  if (ev.kind === 'input' && !ev.adopted && !f.bad) {
    assert.equal(plate, key(ev.pose), `(f) an unsure input held with nothing refused since ${JSON.stringify(ev)}`);
  }
  if (ev.kind === 'input' && was === key(before.good) && plate !== key(s.good)) {
    assert.ok(++f.out <= 1, `(f) the plate left the target a second time past the reach on ${JSON.stringify(ev)}`);
  }
  if (ev.kind === 'input' && !ev.adopted && was === plate && plate === key(s.good) && wasNote) {
    assert.ok(w.note, `(f) the note blinked off on ${JSON.stringify(ev)}`);
  }
  const u = f.input;
  if (ev.kind === 'answer' && u && !u.sure && !u.adopted && was === key(u.pose) && plate !== was) {
    assert.equal(key(ev.pose), key(u.pose), `(f) an answer about another pose moved the plate off ${u.pose}`);
  }
}

// an answer landed (a, by the model host or a failure): what (a) and (f) expect from it
function heard(w, f, a, how, before) {
  const s = { good: w.target() }, pose = a.body.pose, closing = how === 'host' && closes(pose);
  if (closing && (a.tag?.sure || a.tag?.target || key(pose) === key(before.good) || key(pose) === key(s.good))) f.okPose = [...pose];
  if (!closing) f.bad = true; // a refusal or no answer (or a first try's)
  else if (key(pose) !== key(before.good)) f.bad = false;
}

function check(w, ev, before, f) {
  const s = { ...w.T.state(), good: w.target() }, open = w.open(); // the target as onTarget told it
  assert.ok(open.length <= 1, `(d) ${open.length} in flight after ${ev}`);
  const { shown } = w;
  flicker(w, ev, before, s, f);
  if (s.active && shown?.legs) {
    const legs = legsOf(shown.legs);
    assert.ok(closes(shown.legs[0].map((x) => x * 100)), `(a) legs of a pose that does not close after ${ev}`);
    const own = legs === `${shown.plate[0]},${shown.plate[1]}`;
    assert.ok(own || open.length || w.due(), `(a) legs ${legs} under plate ${shown.plate} with nothing asked after ${ev}`);
    assert.ok(own || (f.okPose && legs === legsOf(J(f.okPose))), `(a) trailing legs ${legs}, not the newest the target passed (${f.okPose}) on ${JSON.stringify(ev)}`);
  }
  assert.ok(s.at >= before.at, `(e) the target went back to an older input (${before.at} -> ${s.at}) on ${JSON.stringify(ev)}`);
  if (key(s.good) !== key(before.good)) { // (e)
    const g = s.good, last = key(f.okPose ?? []), refusal = ev.how === 'wrong'
      || (ev.how === 'host' && !closes(ev.pose)) || ((ev.how === 'timeout' || ev.how === 'network') && !ev.from);
    const ok = (ev.kind === 'input' && ev.sure && key(g) === key(ev.pose))
      || (ev.kind === 'answer' && ev.how === 'host' && closes(ev.pose) && key(g) === key(ev.pose))
      || (ev.kind === 'answer' && refusal && key(g) === last); // a refusal of the target: back to the last closed
    assert.ok(ok, `(e) target ${before.good} -> ${g} on ${JSON.stringify(ev)}`);
  }
}

// (g): the sends since `from`, each a user input's newer than the host's newest; the host heads there.
// The page leads (f.lead) once the target becomes a user input's pose after the mark (told by onTarget:
// an input that only passed through the target's pose, superseded before it was decided, is no lead),
// or once it streams;
// a revert keeps the lead of the target it refused: the host was sent that pose and must be sent back.
function sends(w, f, from, t0) {
  for (const { g, how } of w.targets.slice(t0)) {
    if (!how.back) f.lead = !how.adopted && f.users.some((u) => u.i > f.mark && u.k === key(g));
    else if (f.lead) f.users.push({ k: key(g), i: f.i });
  }
  for (const p of w.streams.slice(from)) {
    assert.ok(f.users.some((u) => u.i > f.mark && u.k === key(p)), `(g) streamed ${p}, not a user's input after the host's newest`);
    f.heading = key(p);
    f.lead = true; // a send is the page leading (a user's input taken on the target's own pose tells no onTarget)
  }
}

async function quiesce(w, f) { // answer as the model host until nothing is asked or due
  for (let i = 0; i < 200 && (w.open().length || w.due()); i++) {
    const [a] = w.open(), before = { ...w.T.state(), good: w.target() }, sent0 = w.streams.length, t0 = w.targets.length;
    if (a) reply(a);
    else w.advance(40);
    await flush();
    if (a) heard(w, f, a, 'host', before);
    sends(w, f, sent0, t0);
  }
  const s = w.T.state(), { shown } = w;
  assert.ok(!w.open().length && !w.due(), 'never quiet');
  if (!s.active) return;
  assert.equal(key(shown.plate), key(s.good), '(b) plate is the target');
  assert.equal(!!shown.legs, !!s.vGood?.ok, '(b) legs iff the target closed');
  if (shown.legs) assert.equal(legsOf(shown.legs), `${s.good[0]},${s.good[1]}`, '(b) the target\'s legs');
  assert.ok(s.vP && (s.vP.ok || s.vGood), '(c) the pose shown is answered');
  if (s.vP.ok) assert.equal(key(shown.plate), key(s.P.pose), '(b) a closed latest input is the plate');
  assert.equal(w.note, noteOf(s.vP, key(s.good) !== key(s.P.pose)), '(c) the note is the latest input\'s verdict');
  assert.equal(/did not answer/.test(w.note), !!s.vP.noAnswer, '(c) "did not answer" iff none came');
  if (f.okPose) assert.ok(closes(s.good) || s.vGood?.noAnswer, `(e) at rest on ${s.good}, a refused pose`);
  if (f.lead) assert.equal(f.heading, key(s.good), '(g) the user leads, but the host was not sent the target');
}

async function run(seed, steps) {
  const R = rng(seed), w = world(), pick = (xs) => xs[Math.floor(R() * xs.length)];
  let mode = true, walls = false;
  reach(50);
  // (g)'s world: the user's inputs {k, i}, the newest the host had (mark: event index), where it heads
  const f = { plate: null, note: '', input: null, out: 0, bad: false, okPose: null, users: [], mark: -1, heading: null, i: -1,
    lead: false };
  let i = -1, checked = 0;
  const redraw = () => { // all forgotten; the sliders' pose is the target, as whose it is; Stream: nothing sent
    w.tag(w.T.target(), { sure: true });
    w.T.redraw();
    w.T.streaming(true);
    f.mark = i;
    f.lead = false;
    f.okPose = null;
  };
  redraw();
  await flush();
  f.plate = key(w.shown.plate);
  for (i = 0; i < steps; i++) {
    const before = { ...w.T.state(), good: w.target() }, r = R(), sent0 = w.streams.length, t0 = w.targets.length;
    f.i = i;
    let ev;
    if ((mode || R() < 0.1) && r < 0.35) { // an input while idle: a target set elsewhere
      const pose = R() < 0.1 ? before.P.pose : [pick([0, 10, 20, 30, 40, 60, 70]), pick([0, 5, 10]), 0, 0, 0, 0];
      // stale walls make a sure pose the host refuses (a revert) often: 1 in 3 off the reach
      const adopted = R() < 0.1, sure = !adopted && walls && (closes(pose) || R() < 0.35);
      const sent = !adopted && R() < 0.1; // a dragged plate's (the drag streamed it itself)
      ev = { kind: 'input', pose, sure, adopted, sent };
      if (key(pose) !== key(before.P.pose) || (sure && !before.P.sure)) { // not ignored
        w.tag(pose, ev);
        if (adopted || sent) { f.mark = i; f.lead = false; f.heading = key(pose); } else f.users.push({ k: key(pose), i });
      }
      const fresh = key(pose) !== key(before.P.pose) || (sure && !before.P.sure); // else target.js ignores it
      w.T.input(pose, { sure, adopted, sent });
      // a user's input taken at once on the target's own pose (sure, or back on a target an answer closed) leads,
      // though it tells no onTarget and sends nothing (the host already heads there): a revert after it is sent
      if (fresh && !adopted && !sent && key(pose) === key(w.target())
        && (sure || (f.okPose && key(f.okPose) === key(pose)))) f.lead = true;
    } else if (r < 0.65 && w.open().length) {
      const q = R();
      const [open] = w.open();
      ev = { kind: 'answer', how: q < 0.08 ? 'timeout' : q < 0.12 ? 'network' : q < 0.15 ? 'wrong' : 'host',
        pose: open.body.pose, from: !!open.body.from }; // a retry from pose 0 has no `from`
      reply(open, ev.how);
      await flush();
      heard(w, f, open, ev.how, before);
    } else if (r < 0.85) {
      ev = { kind: 'tick' };
      w.advance(R() * 50);
    } else if (r < 0.89) {
      ev = { kind: 'walls' };
      walls = true;
    } else if (r < 0.91) {
      ev = { kind: 'reconnect' };
      walls = false;
      reach(pick([35, 50]));
      w.T.forget(); // pose.home
      f.okPose = null;
      if (mode) redraw(); // web/control/main.js: hello sets the mode again; idle: the next mode entered does
    } else if (r < 0.94) {
      ev = { kind: mode ? 'idle' : 'redraw' };
      mode = !mode;
      if (mode) redraw();
      else { w.T.idle(); w.T.streaming(false); }
    } else {
      ev = { kind: 'quiesce' };
      if (!mode) continue; // (g) at rest is Stream's
      await quiesce(w, f);
      f.plate = w.shown ? key(w.shown.plate) : null;
      f.note = w.note;
      f.out = 0; // answers closed (or not) in there: a new window
      continue;
    }
    await flush();
    check(w, ev, before, f);
    checked += 1;
    sends(w, f, sent0, t0);
  }
  if (!mode) { redraw(); await flush(); }
  await quiesce(w, f);
  return checked; // the events this seed checked (check() asserts each one): the test asserts it checked some
}

test('invariants (a)–(g) over 3000 random event orders', async () => {
  for (let seed = 1; seed <= 3000; seed++) {
    let ran;
    try { ran = await run(seed, 60); } catch (e) { e.message = `seed ${seed}: ${e.message}`; throw e; }
    assert.ok(ran > 0, `seed ${seed}: the run checked no event`);
  }
});
