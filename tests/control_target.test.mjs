// The Target's decisions (web/control/target.js) against a model of the host,
// over seeded random orders of events — inputs (sure, unsure, adopted),
// answers (closes, refused, no answer in time, network error), time passing,
// the mode leaving and re-entering the sliders, reconnects (walls lost, the
// host's reach may change: its answers are forgotten) —
// with the invariants checked after every event:
//   (a) legs shown are a closed pose's: the plate's own, or (while a question
//       is in flight or due) the last that closed; never stale with nothing asked;
//   (b) at quiescence the plate is the target, legs shown iff the target closed;
//   (c) at quiescence nothing shown is unanswered, and the note is the latest
//       input's verdict ("did not answer" iff it got none);
//   (d) at most one question to the host in flight;
//   (e) the target changes only on a sure input (to it) or an answer that
//       closes (to that pose), a refusal of it sending it back to the last
//       that closed.
//   (f) after a refusal (or no answer), unsure inputs keep the plate on the
//       target until an input closes: dragging on past the reach does not flicker.
import assert from 'node:assert/strict';
import test from 'node:test';
import { makeTarget, noteOf, question } from '../web/control/target.js';

const key = (p) => p.map((x) => x.toFixed(6)).join(',');
let LIMIT = 50; // the model host's reach along x (a reconnect may change it)
const closes = (p) => p[0] < LIMIT;
const J = (p) => [[p[0] / 100, p[1] / 100, 0, 0, 0, 0]]; // a pose's joints in the model (one leg is enough)
const legsOf = (legs) => (legs ? `${legs[0][0] * 100},${legs[0][1] * 100}` : null);
const timeout = () => Object.assign(new Error('signal timed out'), { name: 'TimeoutError' });

function rng(seed) { // mulberry32
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const flush = () => new Promise((r) => setImmediate(r));

function world() {
  let t = 0;
  const timers = [], asks = [], targets = [];
  const w = { shown: null, note: '', shows: 0, targets, asks };
  const place = (body, signal) => new Promise((resolve, reject) => {
    const a = { body, done: false };
    a.answer = (x) => { if (!a.done) { a.done = true; resolve(x); } };
    a.fail = (e) => { if (!a.done) { a.done = true; reject(e); } };
    signal.addEventListener('abort', () => a.fail(signal.reason));
    asks.push(a);
  });
  w.T = makeTarget({ start: [0, 0, 0, 0, 0, 0], place, now: () => t,
    later: (f, ms) => { const h = { at: t + ms, f }; timers.push(h); return h; },
    deadline: () => new AbortController().signal, // timeouts are events here
    onTarget: (g, how) => targets.push({ g, how }), onShow: (v) => { w.shown = v; w.shows++; }, onNote: (s) => { w.note = s; } });
  w.open = () => asks.filter((a) => !a.done);
  w.advance = (ms) => {
    t += ms;
    for (const h of timers.splice(0)) if (h.at <= t) h.f(); else timers.push(h);
  };
  w.due = () => timers.length > 0;
  return w;
}

// the host's answer to an open question, by the model (or a failure)
function reply(a, how = 'host') {
  if (how === 'timeout') a.fail(timeout());
  else if (how === 'network') a.fail(new TypeError('Failed to fetch'));
  else if (how === 'wrong') a.answer({ ok: false, failed: [3], why: 'leg 3 disagrees' });
  else a.answer(closes(a.body.pose) ? { ok: true, joints: J(a.body.pose) } : { ok: false, failed: [1], why: 'leg 1 out of reach' });
}

function check(w, ev, before) {
  const s = w.T.state(), open = w.open();
  assert.ok(open.length <= 1, `(d) ${open.length} in flight after ${ev}`);
  const { shown } = w;
  if (s.active && !s.P.sure && !s.P.adopted && !s.vP && s.lastV && !s.lastV.v.ok) {
    assert.equal(key(shown.plate), key(s.good), `(f) the plate left the target after a refusal on ${JSON.stringify(ev)} state ${JSON.stringify({ P: s.P, vP: s.vP, lastV: s.lastV, at: s.at, good: s.good })}`);
  }
  if (s.active && shown?.legs) {
    const legs = legsOf(shown.legs);
    assert.ok(closes(shown.legs[0].map((x) => x * 100)), `(a) legs of a pose that does not close after ${ev}`);
    assert.ok(legs === `${shown.plate[0]},${shown.plate[1]}` || open.length || w.due(),
      `(a) legs ${legs} under plate ${shown.plate} with nothing asked after ${ev}`);
  }
  assert.ok(s.at >= before.at, `(e) the target went back to an older input (${before.at} -> ${s.at}) on ${JSON.stringify(ev)}`);
  if (key(s.good) !== key(before.good)) { // (e)
    const g = s.good, last = key(before.lastOk?.pose ?? []), refusal = ev.how === 'wrong'
      || (ev.how === 'host' && !closes(ev.pose)) || ((ev.how === 'timeout' || ev.how === 'network') && !ev.from);
    const ok = (ev.kind === 'input' && ev.sure && key(g) === key(ev.pose))
      || (ev.kind === 'answer' && ev.how === 'host' && closes(ev.pose) && key(g) === key(ev.pose))
      || (ev.kind === 'answer' && refusal && key(g) === last); // a refusal of the target: back to the last closed
    assert.ok(ok, `(e) target ${before.good} -> ${g} on ${JSON.stringify(ev)}`);
  }
}

async function quiesce(w, R) { // answer as the model host until nothing is asked or due
  for (let i = 0; i < 200 && (w.open().length || w.due()); i++) {
    const [a] = w.open();
    if (a) reply(a);
    else w.advance(40);
    await flush();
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
}

async function run(seed, steps) {
  const R = rng(seed), w = world(), pick = (xs) => xs[Math.floor(R() * xs.length)];
  let mode = true, walls = false;
  LIMIT = 50;
  w.T.redraw();
  await flush();
  for (let i = 0; i < steps; i++) {
    const before = w.T.state(), r = R();
    let ev;
    if ((mode || R() < 0.1) && r < 0.35) { // an input while idle: a target set elsewhere
      const pose = R() < 0.1 ? before.P.pose : [pick([0, 10, 20, 30, 40, 60, 70]), pick([0, 5, 10]), 0, 0, 0, 0];
      const adopted = R() < 0.1, sure = !adopted && walls && (closes(pose) || R() < 0.05);
      ev = { kind: 'input', pose, sure, adopted };
      w.T.input(pose, { sure, adopted });
    } else if (r < 0.65 && w.open().length) {
      const q = R();
      const [open] = w.open();
      ev = { kind: 'answer', how: q < 0.08 ? 'timeout' : q < 0.12 ? 'network' : q < 0.15 ? 'wrong' : 'host',
        pose: open.body.pose, from: !!open.body.from }; // a retry from pose 0 has no `from`
      reply(open, ev.how);
    } else if (r < 0.85) {
      ev = { kind: 'tick' };
      w.advance(R() * 50);
    } else if (r < 0.89) {
      ev = { kind: 'walls' };
      walls = true;
    } else if (r < 0.91) {
      ev = { kind: 'reconnect' };
      walls = false;
      LIMIT = pick([35, 50]);
      w.T.forget();
    } else if (r < 0.94) {
      ev = { kind: mode ? 'idle' : 'redraw' };
      mode = !mode;
      if (mode) w.T.redraw(); else w.T.idle();
    } else {
      ev = { kind: 'quiesce' };
      await quiesce(w, R);
      continue;
    }
    await flush();
    check(w, ev, before);
  }
  if (!mode) { w.T.redraw(); await flush(); }
  await quiesce(w, R);
}

test('invariants (a)–(f) over 3000 random event orders', async () => {
  for (let seed = 1; seed <= 3000; seed++) {
    try { await run(seed, 60); } catch (e) { e.message = `seed ${seed}: ${e.message}`; throw e; }
  }
});

test('a sure pose that gets no answer leaves no legs up and says so; the next input is asked', async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home closes
  await flush();
  w.advance(40);
  w.T.input([20, 0, 0, 0, 0, 0], { sure: true });
  await flush();
  w.advance(40);
  await flush();
  reply(w.open()[0], 'timeout');
  await flush();
  assert.equal(w.shown.legs, null);
  assert.match(w.note, /did not answer: none in 5 s/);
  w.T.input([21, 0, 0, 0, 0, 0], { sure: true });
  w.advance(40);
  await flush();
  reply(w.open()[0]);
  await flush();
  assert.equal(legsOf(w.shown.legs), '21,0');
  assert.equal(w.note, '');
});

test('a question replaced before it is asked is asked once the shown pose needs it', async () => {
  const w = world();
  w.T.redraw();
  await flush();
  w.T.input([10, 0, 0, 0, 0, 0], { sure: true }); // home still in flight: waits
  w.T.input([60, 0, 0, 0, 0, 0]); // replaces it, unsure
  reply(w.open()[0]); // home
  await flush();
  w.advance(40);
  await flush();
  reply(w.open()[0]); // 60: refused, from the last closed
  await flush();
  reply(w.open()[0]); // and from pose 0
  await flush();
  assert.deepEqual(w.shown.plate, [10, 0, 0, 0, 0, 0]); // the target, sure, never asked: asked now
  w.advance(40);
  await flush();
  assert.equal(w.open()[0].body.pose[0], 10);
  reply(w.open()[0]);
  await flush();
  assert.equal(legsOf(w.shown.legs), '10,0');
});

test('question(): no answer is never a refusal; a refusal stays one when the try from pose 0 gets none', async () => {
  const from = { pose: [1, 0, 0, 0, 0, 0], joints: J([1, 0]) };
  const seq = (...xs) => { let i = 0; return () => { const x = xs[i++]; return x instanceof Error ? Promise.reject(x) : Promise.resolve(x); }; };
  const NO = { ok: false, failed: [2], why: 'w' };
  assert.deepEqual(await question(seq(timeout()), [5], from), { noAnswer: true, error: 'none in 5 s' });
  assert.deepEqual(await question(seq(NO, timeout()), [5], from), { refused: true, failed: [2], why: 'w' });
  assert.deepEqual(await question(seq(NO, { ok: true, joints: 'q' }), [5], from), { ok: true, joints: 'q' });
  assert.deepEqual(await question(seq(NO), [5], null), { refused: true, failed: [2], why: 'w' });
});
