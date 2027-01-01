// What stands between the machine and trusted leg angles, and the one button that fixes it: Calibrate (`calrun.recalibrate`,
// host/served/recalibrate.py) photographs, corrects, goes home and confirms; Stop ends it where it is. `trouble` and `stepOf` are pure.
import { bindLock } from 'hwc/control/gate/bind.js';
import { rowOf, withLegs } from '../gate/boardstate.js';
import { busy, busyAnnounce, button, tag } from 'hwc/control/ui.js';
import { cmd } from 'hwc/control/proto/cmd.js';
import { endWord, inflight } from 'hwc/control/proto/inflight.js';

const STEP = Object.freeze({ look: 'Taking photo', home: 'Going home', settle: 'Finishing', level: 'Measuring the level' });
const ENDED = Object.freeze({ stopped: null, no_camera: 'Camera offline', no_view: 'Camera can\'t see the plate', no_power: 'Motors didn\'t turn on',
  no_leg: 'A leg isn\'t responding', taken: 'Someone else took control', disconnected: 'Machine disconnected', not_settled: 'Couldn\'t confirm the position',
  slipped: 'A leg slipped', level: 'The level could not be measured' });
const FAILED = 'Calibration failed';

const job = (f) => f.host.recalibrate ?? null;
/** Whether Calibrate is offered: the host says null where no camera sees the machine (a simulated one). */
export const offered = (f) => f.host.recalibrate !== null;
/** Whether the calibration runs. */
export const calibrating = (f) => job(f)?.running === true;
/** The running step in words, null while none runs. */
export const stepOf = (f) => (calibrating(f) ? STEP[job(f).step] ?? 'Calibrating' : null);
/** How the last run failed, null: it did not, none ran, or it was stopped (whoever stopped it knows). */
export function failureOf(f) {
  const result = job(f)?.result;
  if (!result || result.ok)
    return null;
  return Object.hasOwn(ENDED, result.code) ? ENDED[result.code] : FAILED;
}

/** What the last calibration found of the legs that had turned on their motors, a sentence each: it put them right, and only a hand can tighten them. */
export const slidOf = (f) => Object.entries(job(f)?.result?.slid ?? {}).map(([leg, deg]) => `Leg ${leg} had slipped ${Math.abs(deg).toFixed(1)}°: tighten it`);

const alarmOf = (name, legs) => {
  const row = rowOf(name);
  return row?.alarm ? { text: withLegs(row.alarm, legs), fix: row.out === 'calibrate', dismiss: row.out === 'dismiss' } : null;
};
/** The code of the hold (host/safety/powerrules.py held_code: a board state's name; the text after it is the CLI's) that refuses every motion, null while none stands. */
/** The drives whose position is lost (none while a calibration runs): the Machine window's cells.
 *  @param {any} f */
export const lost = (f) => (calibrating(f) ? [] : f.host.zeros?.legs ?? []);
export const holdOf = (f) => f.host.power?.held?.split(':', 1)[0] ?? null;

// the leg angles are not to be trusted: the alarm that says so, null while they are
function doubtOf({ host: { zeros }, cal }) {
  if (!zeros?.unverified && cal?.tilt?.status !== 'doubt')
    return null;
  const legs = zeros?.legs;
  return alarmOf(legs?.length ? 'position_lost' : 'turn_doubt', legs);
}

/** The alarm of a frame: {text, fix, dismiss} (fix: Calibrate is the way out; dismiss: the operator may wave it off), null when nothing is wrong. */
export function trouble(f) {
  const state = f.board?.state;
  if (f.host.folded)
    return { text: 'Leg folded', fix: true };
  const doubt = doubtOf(f);
  if (doubt)
    return doubt;
  if (state === 'no_motor_power' && f.host.power?.motor === 'off')
    return null; // switched off: the state's word says it, nothing is wrong
  return alarmOf(state, f.board?.legs) ?? alarmOf(holdOf(f));
}

/** The × of an alarm the operator can explain: the machine was turned by hand, no leg slipped. */
export function dismissButton({ send, gate, refuse }) {
  const node = bindLock(tag(button('×', () => {
    cmd.run(send, 'calrun', 'dismiss', {}, refuse);
  }, { title: 'I turned it: clear this' }), 'calrun.dismiss', 'cal-dismiss'), gate, 'calrun.dismiss');
  node.classList.add('dismiss');
  node.setAttribute('aria-label', 'Clear this warning');
  node.hidden = true;
  return node;
}

/** The way out of a doubted position where no camera sees the machine (a simulated one): the simulated machine starts again. */
export function restartButton({ send, gate, refuse }) {
  const node = bindLock(tag(button('Restart', () => {
    cmd.run(send, 'sim', 'reset', {}, refuse);
  }, { title: 'Start the simulated machine again' }), 'sim.reset', 'power.restart'), gate, 'sim.reset');
  node.classList.add('primary');
  node.hidden = true;
  return { node, show(on) {
    if (node.dataset.absent === undefined)
      node.hidden = !on;
  } };
}

/** The two faces of the one button: `start` and `stop`. */
export function calibrateButton({ send, gate, refuse }) {
  let again = false; // the last run failed: the same button, its words say so
  const start = bindLock(tag(button('Calibrate', () => {
    cmd.run(send, 'calrun', 'recalibrate', {}, refuse);
  }, { title: 'Photo, correct, go home, confirm' }), 'calrun.recalibrate', 'recalibrate'), gate, 'calrun.recalibrate');
  const stop = bindLock(tag(button('Stop', () => {
    cmd.run(send, 'calrun', 'job.stop', {}, refuse);
  }, { title: 'Stop calibrating and hold here' }), 'calrun.job.stop', 'cal-job-stop'), gate, 'calrun.job.stop');
  stop.hidden = true;
  const paint = () => {
    const label = again ? 'Try again' : 'Calibrate';
    if (inflight.asking('calrun.recalibrate'))
      busyAnnounce(start, 'Starting…', 'Calibrate');
    else {
      const end = endWord('calrun.recalibrate');
      if (end === 'done')
        busy(start, null); // taken is not finished: the steps are the progress line's
      else
        busyAnnounce(start, null, 'Calibrate', end);
      start.textContent = label;
    }
  };
  return {
    start, stop, paint,
    show({ running, failed, primary, here = true }) {
      again = failed;
      start.classList.toggle('primary', primary);
      if (start.dataset.absent === undefined) {
        const from = running ? start : stop, focused = !from.hidden && document.activeElement === from;
        start.hidden = running || !here;
        stop.hidden = !running;
        if (focused)
          (running ? stop : start).focus(); // the button under the keyboard went: its other face takes the focus
      }
      paint();
    },
  };
}
