// The replay page's run kinds: what a run is (meta.kind) decides how the page draws and reports it.
// kindOf(run): meta.kind, or 'sim-ball' for the recordings made before the field (evals/record.py writes it now).
// kindFor(run): that kind's {load, frame}; a kind this page does not know gets `generic`, which shows what every run has (its
// label, how it ended, a setpoint ghost when it has one) and never throws. loadRun and frameRun catch a known kind's own failure and
// say it on the facts line: one bad recording does not take the page down.
// parts (main.js): ghost, plot, showEst, word, say, now, facts, right (the column), makeBall, and `state`: the kinds' memory
// between runs (the ball, the legs panel). Nothing here imports three: the page passes its builders in.
import * as ui from '../control/ui.js';
import { endedWord } from '../control/routinefacts.js';
import { num } from 'hwc/ui/format.js';
import { put } from 'hwc/ui/dom.js';
// the facts line: what is known, in the words the other pages use, joined
const facts = (...parts) => parts.filter(Boolean).join(' · ');
// a run and its machine as a person calls them: the board's serial ("real:sn:…") stays in the file
const called = (run) => run.meta.routine?.name ?? String(run.label ?? '').split(' machine: ').at(-1);
const machineOf = (m) => (m == null ? null : String(m).split(':')[0]);
const LEG_SCALE = 0.5; // deg: a leg's error that fills its bar

const simBall = {
  load(run, ctx, p) {
    p.plot.root.hidden = false;
    const { metrics: m, plate_top: plateTop, frames } = run.meta;
    p.state.ball?.dispose();
    p.state.ball = p.makeBall(ctx.v, ctx.rig, plateTop);
    p.state.ball.showEstimate(p.showEst.get());
    put(p.say, run.label);
    put(p.facts, `settled ${m.settle === null ? 'never' : `after ${m.settle.toFixed(2)} s`} · farthest ${m.max_r.toFixed(0)} mm`
      + ` · peak tilt ${m.peak_tilt.toFixed(1)}° · hop ${m.hop.toFixed(2)} mm${m.lost ? ' · LOST' : ''}`);
    p.plot.load({ t: run.t, truth: run.extra.truth, est: run.extra.est, frames, target: run.meta.target, settle_mm: run.meta.settle_mm });
    return `${frames.length} camera frames read`;
  },
  frame(s, run, p) {
    const { setpoint, setpoint_joints: setpointJoints, ball_pos: pos, ball_quat: quat, truth, est } = s.extra;
    const { metrics: m, target, ball: kind } = run.meta;
    p.ghost.place(setpoint, setpointJoints);
    if (!p.state.ball)
      return;
    p.state.ball.set({ pos, quat }, kind.kind, kind.radius);
    p.state.ball.estimate(est[0] === null ? null : { pos: est }, s.base.pose);
    const r = Math.hypot(truth[0] - target[0], truth[1] - target[1]);
    const tilt = Math.hypot(setpoint[3], setpoint[4]);
    put(p.word, s.ended ? 'done' : m.settle !== null && s.t >= m.settle ? 'settled' : 'balancing');
    const off = est[0] === null ? null : Math.hypot(est[0] - truth[0], est[1] - truth[1]);
    put(p.now, `t ${num(s.t, 3, 6)} s · ball ${num(r, 1, 5)} mm from target · estimate off by ${num(off, 2, 5)} mm · tilt ${num(tilt, 1, 4)}°`);
  },
};

const script = {
  load(run, ctx, p) {
    p.state.ball?.dispose();
    p.state.ball = null;
    p.plot.root.hidden = true; // no ball, no camera, no plot: a script of the served machine (host/served/realrecord.py)
    put(p.say, called(run));
    put(p.facts, facts(machineOf(run.meta.machine), run.meta.routine ? null : run.meta.script, endedWord(run.meta.ended)));
    return undefined; // (hwc's status line already says how many samples)
  },
  frame(s, run, p) {
    const { setpoint, setpoint_joints: sj } = s.extra;
    p.ghost.place(setpoint, sj);
    put(p.word, s.ended ? 'done' : 'running');
    put(p.now, `t ${num(s.t, 3, 6)} s · tilt ${num(Math.hypot(setpoint[3], setpoint[4]), 1, 4)}° · heave ${num(setpoint[2], 1, 5)} mm`);
  },
};

// A session recording of the served machine (host/served/realsessionrec.py, meta.kind "session"): the setpoint ghost as a script's, and the event log's
// lines beside it (meta.events: the modes, moves and power changes, in the run's seconds); the last one the playhead has passed is marked.
function eventsPanel(p, events) {
  if (p.state.events)
    p.state.events.box.remove();
  const rows = events.map((e) => {
    const { t, kind, ...rest } = e;
    const more = Object.entries(rest).filter(([, v]) => v !== null && typeof v !== 'object').map(([k, v]) => `${k} ${v}`).join(' · ');
    return { t, row: ui.el('li', {}, `${num(t, 2, 7)} s  ${kind}${more === '' ? '' : `  ${more.length > 70 ? `${more.slice(0, 67)}…` : more}`}`) };
  });
  const box = ui.el('section', { class: 'panel' }, ui.el('h2', {}, `Events (${events.length})`), ui.el('ul', { class: 'muted' }, ...rows.map((r) => r.row)));
  p.right.append(box);
  p.state.events = { box, rows, last: -1 };
  return p.state.events;
}

const session = {
  load(run, ctx, p) {
    p.state.ball?.dispose();
    p.state.ball = null;
    p.plot.root.hidden = true; // no ball, no camera, no plot: the machine's ticks and its event log
    const events = eventsPanel(p, run.meta.events ?? []);
    put(p.say, run.label);
    put(p.facts, facts(machineOf(run.meta.machine), endedWord(run.meta.ended), `${events.rows.length} events${run.meta.events_dropped ? ` (${run.meta.events_dropped} dropped)` : ''}`));
    return undefined;
  },
  frame(s, run, p) {
    const { setpoint, setpoint_joints: sj } = s.extra;
    p.ghost.place(setpoint, sj);
    const ev = p.state.events;
    const last = ev.rows.findLastIndex((r) => r.t <= s.t);
    if (last !== ev.last) {
      ev.rows[ev.last]?.row.removeAttribute('aria-current');
      ev.rows[last]?.row.setAttribute('aria-current', 'true');
      ev.last = last;
    }
    put(p.word, s.ended ? 'done' : 'running');
    put(p.now, `t ${num(s.t, 3, 6)} s · tilt ${num(Math.hypot(setpoint[3], setpoint[4]), 1, 4)}° · heave ${num(setpoint[2], 1, 5)} mm`);
  },
};

// A tape of the legs bench (host/tapes/tapeout.py via host/served/tape_export.py): the crank is drawn as joint A of each leg; the panel shows,
// per leg, the command, the read and the error at the time shown, the worst leg highlighted.
function legsPanel(p) {
  if (p.state.legs)
    return p.state.legs;
  const rows = [];
  const box = ui.el('section', { class: 'panel' }, ui.el('h2', {}, 'Legs: command, read, error'));
  for (let i = 0; i < 6; i++) {
    const line = ui.el('div', { class: 'muted' }, '');
    const bar = ui.el('i', {});
    box.append(ui.el('div', { class: 'legbar' }, line, ui.el('div', { class: 'bar' }, bar)));
    rows.push({ line, bar });
  }
  p.right.append(box);
  p.state.legs = { box, rows };
  return p.state.legs;
}

export const statLine = (st) => (st?.error ? `stat failed: ${st.error}` : st?.slow ? 'too slow for a delay' : st ? `delay ${num(st.delay_ms, 2, 0)} ms · rms ${num(st.rms, 3, 0)}°` : 'no stat');

const tapeLegs = {
  load(run, ctx, p) {
    p.state.ball?.dispose();
    p.state.ball = null;
    p.plot.root.hidden = true;
    legsPanel(p);
    const m = run.meta;
    const check = m.crank_check_deg == null ? 'no encoder reads' : `max ${num(m.crank_check_deg, 4, 0)}° off the reads`;
    const drops = m.lossy === null ? 'unknown (tape/0)' : m.lossy ? 'lost lines' : 'none';
    put(p.say, run.label);
    put(p.facts, `${machineOf(m.machine) ?? '?'} · ${m.drawn ?? 'unverified crank mapping'} (${check}) · ${statLine(m.stat)} · drops: ${drops}`);
    return `${run.t.length} samples`;
  },
  frame(s, run, p) {
    const x = s.extra;
    p.ghost.place(x.setpoint, x.setpoint_joints);
    const { rows } = legsPanel(p);
    let worst = 0;
    for (let i = 0; i < 6; i++)
      if (Math.abs(x.err[i]) > Math.abs(x.err[worst]))
      worst = i;
    for (let i = 0; i < 6; i++) {
      put(rows[i].line, `leg ${i}  cmd ${num(x.theta_cmd[i], 2, 7)}°  read ${num(x.theta_read[i], 2, 7)}°  err ${num(x.err[i], 3, 7)}°`);
      rows[i].bar.style.width = `${Math.min(100, (100 * Math.abs(x.err[i])) / LEG_SCALE)}%`;
      if (i === worst)
        rows[i].line.className = 'muted hot'; else
        rows[i].line.className = 'muted';
    }
    put(p.word, s.ended ? 'done' : 'running');
    put(p.now, `t ${num(s.t, 3, 6)} s · worst leg ${worst} · err ${num(x.err[worst], 3, 6)}°`);
  },
};

// a kind this page does not know: what every run has
const generic = {
  load(run, ctx, p) {
    put(p.say, String(run.label ?? ''));
    put(p.facts, facts(run.meta?.kind ?? 'run', endedWord(run.meta?.ended)));
    return undefined;
  },
  frame(s, run, p) {
    const x = s.extra ?? {};
    if (x.setpoint && x.setpoint_joints)
      p.ghost.place(x.setpoint, x.setpoint_joints);
  },
};

const KINDS = { 'sim-ball': simBall, script, session, 'tape-legs': tapeLegs };
export const kindOf = (run) => run?.meta?.kind ?? 'sim-ball';
const kindFor = (run) => (Object.hasOwn(KINDS, kindOf(run)) ? KINDS[kindOf(run)] : generic);

export function loadRun(run, ctx, p) {
  p.state.events?.box.remove(); // the session kind's event list belongs to its run: another run (of any kind) starts without it
  p.state.events = null;
  p.plot.loadImu(run); // the plate IMU's strips (plot.js): any kind, when the run carries its series (meta.streams.imu)
  try {
    return kindFor(run).load(run, ctx, p);
  } catch (e) {
    put(p.facts, `${kindOf(run)}: ${e.message}`);
    console.error(e);
    return undefined;
  }
}

export function frameRun(s, run, p) {
  try {
    p.plot.at(s.t); // the playhead on the ball plot and the IMU strips, whatever the kind
    kindFor(run).frame(s, run, p);
  } catch (e) {
    if (p.state.frameError !== e.message) {
      p.state.frameError = e.message;
      console.error(e);
    }
  }
}
