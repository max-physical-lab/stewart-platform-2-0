// What stands between the machine and trusted leg angles, and the one button that fixes it: Calibrate (`calrun.recalibrate`,
// host/served/recalibrate.py) photographs, corrects, goes home and confirms; Stop ends it where it is. `trouble` and `stepOf` are pure.
import { bindLock } from '../gate/bind.js';
import { BOOTING, FAULT, OFF, stateOf } from '../gate/powerstate.js';
import { busy, busyAnnounce, button, tag } from '../ui.js';
import { cmd } from '../proto/cmd.js';
import { endWord, inflight } from '../proto/inflight.js';

const STEP = Object.freeze({ look: 'Taking photo', home: 'Going home', settle: 'Finishing' });
const ENDED = Object.freeze({ stopped: null, no_camera: 'Camera offline', no_view: 'Camera can\'t see the plate', no_power: 'Motors didn\'t turn on',
  no_leg: 'A leg isn\'t responding', taken: 'Someone else took control', disconnected: 'Machine disconnected', not_settled: 'Couldn\'t confirm the position' });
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

function lostLegs(legs) {
  if (!legs?.length)
    return 'Position not confirmed';
  return legs.length === 1 ? `Leg ${legs[0]} position lost` : `Legs ${legs.join(', ')} position lost`;
}

/** The alarm of a frame: {text, fix} (fix: Calibrate is the way out), null when nothing is wrong. */
export function trouble(f) {
  const { folded, lost, zeros } = f.host;
  if (folded)
    return { text: 'Leg folded', fix: true };
  if (zeros?.unverified || f.cal?.tilt?.status === 'doubt')
    return { text: lostLegs(zeros?.legs), fix: true };
  if (lost && f.host.power?.motor !== 'off' && ![OFF, BOOTING].includes(stateOf(f))) // motors with no power give no angles: nothing is wrong
    return { text: 'Position unknown', fix: true };
  return stateOf(f) === FAULT ? { text: 'Safety stop', fix: false } : null;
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
