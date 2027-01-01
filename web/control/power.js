// The Machine window (id `power`; pinned: the page's one E-stop, never off the desk): what the machine is doing, what is wrong with it and the
// commands that change that. Top to bottom: its state in one word, one line of progress (or how far it is from its target), a cell per
// leg, the alarm, the commands, then what a press was refused. Which commands may run is the host's (frame.power_can,
// host/safety/powerrules.py; the gate); the page decides none of it.
// - E-stop is never disabled (DV8). With the line down it is refused here and nothing is queued; an unanswered one stays said (stopcue.js).
// - Release and Motor off let the plate go, so they take two presses within ARM_MS.
// - `frame` is always the live machine's; `update` is the frame on show, which is a recording's while one plays.
import { policy } from 'hwc/control/policy.js';
import { words } from 'hwc/control/hostwords.js';
import { ARM_MS, arming, busyAnnounce, button, el, lockNode, num, put, tag } from 'hwc/control/ui.js';
import { notice, progress, reasonLine, stateWord } from 'hwc/control/notice/index.js';
import { has } from './verbmsg.js';
import { cmd } from './proto/cmd.js';
import { WHY, openGate } from 'hwc/control/gate/gate.js';
import { bindLock } from 'hwc/control/gate/bind.js';
import { endWord, inflight } from './proto/inflight.js';
import { stopCues } from './stopcue.js';
import { BOOTING, CLEARING, ENABLING } from 'hwc/control/gate/powerstate.js';
import { stillOn } from './power/view.js';
import { makeMotor } from './power/motor.js';
import { calibrateButton, calibrating, dismissButton, failureOf, offered, restartButton, slidOf, stepOf, trouble } from './power/recovery.js';

export { ARM_MS };
const NOT_NOW = 'Not possible now';
const NO_FRAME = 'Waiting for the machine';
const CONFIRM = 'Sure?';
const CHECKING = 'Checking the legs: the plate moves about 3 mm'; // while the drives come on (firmware/g474/core/fw_prove.c)
const NO_ANSWER = 'No answer';
const DRIVE = Object.freeze({ on: 'on', off: 'off', tripped: 'safety stop', clearing: 'clearing' });
// why Enable waits, when another line of the window says it already: the state's word, or Clear standing in Enable's place
const SAID = Object.freeze(['no_report', 'state_not_allowed', 'link_down', 'host_dead', 'tripped']);
const PASSING = Object.freeze([BOOTING, ENABLING, CLEARING]); // the state's word is the whole story: it ends by itself
const AWAY = 0.1; // mm, deg: nearer the target than this it is there, and nothing is said

const legWord = (drive, i, lost) => (lost.includes(i) ? 'position lost' : DRIVE[drive] ?? 'not responding');

/** @param {any} desk @param {(m: object) => any} send @param {{ clock?: () => number, later?: (fn: () => void, ms: number) => any, gate?: import('hwc/control/gate/gate.js').Gate }} [o] */
export function powerCard(desk, send, { clock = () => performance.now(), later = policy.after, gate = openGate() } = {}) {
  const word = el('span', { class: 'pword', 'data-c': 'also' }, '–');
  const dots = el('span', { class: 'legdots', 'data-only': 's', 'data-c': 'also' });
  const bar = progress(), off = el('span', { class: 'off' }, '');
  const line = el('div', { class: 'machine-line' }, off, bar.root, dots);
  const cells = el('div', { class: 'cells legs6', 'data-min': 'm' });
  const alarm = notice({ level: 'assertive', className: 'note bad machine-alarm' });
  const failure = notice({ level: 'assertive', className: 'note bad' });
  const lockLine = reasonLine();
  const stopCue = notice({ level: 'assertive', className: 'note warn' });
  const said = notice({ level: 'assertive', className: 'note bad' });
  let stuck = false;

  const say = (text, { sticky = false, tone = 'bad' } = {}) => {
    stuck = sticky && text !== '';
    said.root.className = `note ${tone}`;
    if (text === '')
      said.clear();
    else
      said.show(text, { sticky, ms: policy.notice.alarm, level: tone === 'bad' ? 'assertive' : 'polite', onEnd: () => {
        stuck = false;
      } });
  };
  const showCues = (texts) => {
    if (texts.length)
      stopCue.show(texts.join(' · '), { sticky: true });
    else
      stopCue.clear();
  };
  stopCues.on(showCues);
  showCues(stopCues.list());

  const refuse = (r) => say(r.message);
  const act = (action, extra = {}) => {
    say('');
    cmd.run(send, 'power', action, extra, refuse);
  };
  const arm = arming(clock);
  const live = (what) => arm.live(what);
  const twice = (what, go) => {
    const done = arm.press(what);
    if (done)
      go();
    paint();
    if (!done)
      later(paint, policy.notice.arm);
  };
  const busyOr = (node, key, busyText, label, name) => {
    if (inflight.asking(key))
      busyAnnounce(node, busyText, name);
    else {
      busyAnnounce(node, null, name, endWord(key));
      node.textContent = label;
    }
  };

  const enable = tag(button('Enable', () => act('enable'), { title: 'Hold here with the motors on. From off, the plate first moves about 3 mm and back' }), 'power.enable', 'power.enable');
  const clear = tag(button('Clear', () => act('clear'), { title: 'Clear the safety stop' }), 'power.clear', 'power.clear');
  const release = tag(button('Release', () => {
    if (!inflight.asking('power.release'))
      twice('release', () => act('release'));
  }, { title: 'Let go of the plate' }), 'power.release', 'power.release');
  const stop = tag(button('E-stop', () => act('stop'), { variant: 'danger', title: 'Stop now and hold' }), 'power.stop', 'power.stop');
  const park = bindLock(tag(button('Park', () => {
    say('');
    cmd.run(send, 'park', null, {}, refuse);
  }, { title: 'Go to the rest pose, then let go' }), 'park', 'power.park'), gate, 'park');
  const calibrate = calibrateButton({ send, gate, refuse });
  const dismiss = dismissButton({ send, gate, refuse });
  const restart = restartButton({ send, gate, refuse });
  const motor = makeMotor({ act, twice, live, busy: busyOr });

  const w = desk.add({ id: 'power', kind: 'card', title: 'Machine', sizes: ['s', 'm'], widths: { s: 248, m: 284 }, pinned: true,
    head: [word], body: [line, cells, el('div', { class: 'machine-warn' }, alarm.root, dismiss), failure.root,
      el('div', { class: 'cells three' }, enable, clear, release, stop, park, calibrate.start, calibrate.stop, restart.node, motor.node),
      lockLine.root, stopCue.root, said.root] });
  w.root.classList.add('machine');

  let last = '', why = null, held = null, p0 = null, can = null, switches = false;
  let seen = { status: { text: '–', tone: '' }, progress: null, dist: null, deg: null };
  let movedAt = -Infinity; // the last frame that refused a release because a crank moved
  let step = null, wasRunning = false, fix = false, warned = false; // warned: the × is the next press, not Enable
  let alarmText = '';

  const no = (action) => (can ? can[action] : 'no_report'); // null: may
  const noRelease = () => no('release') ?? (clock() - movedAt < policy.release.rest ? 'moving' : null);
  const sayNo = (code) => (code == null ? null : code === 'no_report' ? NO_FRAME : words.power[code] ?? NOT_NOW);

  function paintLine() {
    const p = seen.progress, away = Math.max(seen.dist ?? 0, seen.deg ?? 0) >= AWAY;
    if (step)
      bar.show({ value: p ? Math.min(1, Math.max(0, p.f)) : null, text: step });
    else
      bar.show(p ? { value: Math.min(1, Math.max(0, p.f)), text: p.label } : null);
    put(off, step || p || !away ? '' : `${num(seen.dist, 2)} mm · ${num(seen.deg, 1)}° off target`);
  }
  function show(s) {
    seen = s;
    stateWord(word, s.status.text);
    word.className = `pword ${s.status.tone}`;
    paintLine();
  }
  function showLegs(drives, lost) {
    const cls = (d, i) => (lost.includes(i) ? `${d} lost` : d);
    cells.replaceChildren(...drives.map((d, i) => el('span', { class: `legcell ${cls(d, i)}`, title: legWord(d, i, lost) }, `L${i}`)));
    dots.replaceChildren(...drives.map((d, i) => el('i', { class: cls(d, i), title: `L${i} ${legWord(d, i, lost)}` })));
  }
  // the one visible reason a command waits (a locked button's own is its title, which touch and most eyes never meet): what holds every
  // command, else what holds Enable, unless the alarm above already names the way out or the state's word says it (offline)
  function whyLocked() {
    if (held === WHY.down)
      return null;
    const code = no('enable');
    if (!held && !fix && !why && p0?.state === ENABLING)
      return CHECKING;
    if (held || fix || why || code === null || SAID.includes(code) || PASSING.includes(p0?.state))
      return held;
    const text = sayNo(code);
    return text === alarmText ? null : text;
  }
  function paint() {
    lockLine.set(whyLocked());
    const clearing = !!can && can.clear === null;
    enable.hidden = clearing;
    clear.hidden = !clearing;
    const enBlock = no('enable') !== null || !!why;
    lockNode(enable, enBlock ? why || sayNo(no('enable')) || NOT_NOW : null);
    enable.classList.toggle('primary', !enBlock && !fix && !warned);
    busyOr(enable, 'power.enable', 'Enabling…', stillOn(p0) ? 'Resume' : 'Enable', 'Enable');
    lockNode(clear, why || null);
    const relNo = noRelease();
    lockNode(release, relNo !== null || held ? held || sayNo(relNo) || NOT_NOW : null);
    busyOr(release, 'power.release', 'Releasing…', live('release') ? CONFIRM : 'Release', 'Release');
    busyOr(park, 'park', 'Parking…', 'Park', 'Park');
    calibrate.paint();
    motor.paint(p0, switches, held);
  }
  // a standing line: written only when its words change, so it is announced once
  const stand = (line_, text) => {
    if (line_.root.textContent !== text)
      line_.show(text, { sticky: true });
  };
  // what is wrong and how the calibration goes, from the live frame
  function showTrouble(f) {
    const running = calibrating(f), wrong = running ? null : trouble(f), failed = running ? null : failureOf(f);
    step = stepOf(f);
    fix = wrong !== null && wrong.fix;
    alarmText = wrong === null ? '' : wrong.text;
    stand(alarm, alarmText);
    warned = wrong?.dismiss === true;
    dismiss.hidden = !warned;
    stand(failure, fix && failed ? failed : '');
    if (wasRunning && !running && !fix)
      sayEnd(f, failed);
    wasRunning = running;
    calibrate.show({ running, failed: fix && failed !== null, primary: fix, here: offered(f) });
    restart.show(fix && !offered(f));
  }
  function sayEnd(f, failed) {
    if (failed)
      say(failed);
    else if (f.host.recalibrate?.result?.ok)
      say(['Calibrated', ...slidOf(f)].join('. '), { tone: 'ok', sticky: slidOf(f).length > 0 });
  }

  inflight.on((key, entry) => {
    if (!key.startsWith('power.') && key !== 'park' && key !== 'calrun.recalibrate')
      return;
    paint();
    if (entry?.state === 'timeout' && key !== 'power.stop') // (a Stop's silence is its cue's)
      say(NO_ANSWER);
  });

  return {
    root: w.root,
    /** w_: what holds Enable and Clear; held_: what holds Release and the motor switch (a calibration does not: they end it) */
    gate(w_, held_ = null) {
      why = w_ ?? null;
      held = held_;
      paint();
    },
    hello() {
      switches = !!has('power', 'motor');
      paint();
    },
    /** the last session's machine goes: nothing is shown until a frame says it (#245) */
    forget() {
      last = '';
      p0 = can = null;
      movedAt = -Infinity;
      step = null;
      fix = wasRunning = warned = false;
      say('');
      alarm.clear();
      dismiss.hidden = true;
      restart.show(false);
      failure.clear();
      showLegs([], []);
      show({ status: { text: '–', tone: '' }, progress: null, dist: null, deg: null });
      calibrate.show({ running: false, failed: false, primary: false });
      paint();
    },
    /** a live frame: the drives, what may run, the trouble */
    frame(f) {
      const p = f.host.power ?? null;
      p0 = p;
      can = f.power_can ?? null;
      if (no('release') === 'moving')
        movedAt = clock();
      const key = p ? `${p.state}|${p.drives.join()}|${p.fault}|${p.motor}|${JSON.stringify(can)}` : '';
      if (key !== last && !stuck && last !== '')
        say(''); // the state moved on: why it would not take a command is old news
      last = key;
      showTrouble(f);
      showLegs(p?.drives ?? [], calibrating(f) ? [] : f.host.zeros?.legs ?? []);
      paint();
    },
    /** the frame on show: {status: {text, tone}, progress: {f, label} | null, dist mm | null, deg} */
    update: show,
    /** no frame to show: a new run or mode, or the line down */
    reset(text = '–') {
      show({ status: { text, tone: '' }, progress: null, dist: null, deg: null });
    },
    alert: (text, sticky = false) => say(text, { sticky }),
    sticky: () => stuck,
    status: { set: (t) => say(t ?? ''), clear: () => say('') },
    failed: (msg) => say(msg),
  };
}
