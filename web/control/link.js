// The control page's line to the host (host/server.py /ws): the page is the
// operator's panel, the host the only controller. It sends the host's
// commands ({type: mode|stream|move|script|stopScript}) and the simulated
// world's actions ({type: sim, action}), and hands on what comes back:
// hello (on every connect: this page's id `you`, rates, drive limits,
// scripts, the session's mode), frames (hwc/1: t, q, base.pose, mode, paused, k at the top, then {host, sim}), and for this page's
// own commands only, planned moves, the sliders' ranges, the pitcher's
// previews and refusals ({re: the command's type, action (a sim's), message});
// errors and throws are the session's or the world's (every page). The line itself (dial, redial,
// the silence watchdog, ordering) is hwc's (hwc/web/operator/link.js); this file adds the hub (hubtarget.js: `retarget` moves the line
// to another machine's hub without loading again), the lease URL
// (role=gui: host/session/leasing.py) and the dispatch by message type. Frames are handed on at the host's
// pace by makeHandOn (playout.js). A handler that throws is logged and costs its own message only.
import { makeLink as makeHwcLink } from 'hwc/operator/link.js';
import { makeHandOn } from './playout.js';
import { cmd } from './proto/cmd.js';
import { inflight } from './proto/inflight.js';
import { hubTarget } from './hubtarget.js';

// a frame is stamped when it arrives (inflight.arrive), before playout holds it: a frame received before a command was sent is not
// taken as its answer when playout hands it on after the press
export function arrivalStamped(handOn) {
  return { ...handOn, push: (f) => {
    inflight.arrive(f);
    handOn.push(f);
  } };
}

export function makeLink({ onHello = (..._a) => {}, onFrame = (..._a) => {}, onPlan = (..._a) => {}, onRanges = (..._a) => {},
  onRefused = (..._a) => {}, onError = (..._a) => {}, onDown = (..._a) => {}, onOpen = (..._a) => {}, onWarming = (..._a) => {},
  onThrow = (..._a) => {}, onPreview = (..._a) => {}, onReadiness = (..._a) => {}, onCal = (..._a) => {}, onTrial = (..._a) => {}, onRecorded = (..._a) => {}, onRuns = (..._a) => {}, onJobStopped = (..._a) => {}, onFan = (..._a) => {}, onRoutines = (..._a) => {},
  now = () => performance.now() } = {}) {
  // role=gui: a person's page (host/session/leasing.py: with this server's own Origin, which a browser sends, it may take the lease)
  const query = '?progress=1&role=gui';
  // the types a verb answers to this page only (their own function: onMessage's chain stays under the complexity limit):
  // a routines verb's answer (web/control/script/main.js; the Playground gives no hook), the fan's or lamp's state as the G474 answered it (panels/fan.js)
  const toThisPage = (m) => {
    if (m.type === 'routines')
      onRoutines(m);
    else if (m.type === 'fan' || m.type === 'light')
      onFan(m);
    else if (m.type === 'power' && m.action === 'stop' && m.ok === true)
      inflight.reply('power.stop', m.ask);
    else if (m.type === 'power' && m.data?.unsaved)
      onError({ message: m.data.unsaved });
  }; // Motor on/off was done, its record was not written
  // the page's clock is in seconds for makeHandOn (its delay and base are in s)
  let pacer = null; // the line's playout (hwc makes it through `playout` below): retarget drops what it holds
  const line = makeHwcLink({
    url: hubTarget.wsUrl(query), now,
    playout: (deliver) => (pacer = arrivalStamped(makeHandOn(deliver, () => performance.now() / 1000))),
    onHello, onFrame,
    onMessage: (m) => { // what is not a frame is handled in its place among them (hwc orders it after the frames sent before it)
      toThisPage(m);
      if (m.type === 'warming')
        onWarming(m); // while the host builds its session (?progress=1), before the hello
      else if (m.type === 'planned')
        onPlan(m);
      else if (m.type === 'ranges')
        onRanges(m);
      else if (m.type === 'refused')
        onRefused(m);
      else if (m.type === 'error')
        onError(m);
      else if (m.type === 'throw')
        onThrow(m.throw); // every page's: a throw let go, with the host's arc
      else if (m.type === 'preview')
        onPreview(m.throw); // this page's aim, solved by the host
      else if (m.type === 'readiness')
        onReadiness(m); // which modes may run now, anew
      else if (m.type === 'cal' || m.type === 'calrun')
        onCal(m); // the Calibrate tab's reads and writes' replies (calibrate/panel.js)
      else if (m.type === 'trial')
        onTrial(m); // a real trial's end: its stage, mode, how it ended and whether its evidence passed
      else if (m.type === 'runs')
        onRuns(m); // the recorded runs' catalogue (a reply to this page's list, or any page's delete)
      else if (m.type === 'recorded')
        onRecorded(m); // a script's recording is written (name, samples, how its run ended)
      else if (m.type === 'job_stopped')
        onJobStopped(m); // a Stop's cancel report: which job, its stage, what the calibration file took (the Calibrate card)
    },
    // ever: a line has been up (a failed redial is not "no host")
    onState: (s, ever) => {
      if (s === 'up')
        onOpen(); // until the hello: the session may be building
      else {
        inflight.down('link down'); // nothing more will answer: the asks end now (proto/inflight.js down)
        onDown(s === 'moving' ? 'switching machine…' : ever ? 'the host went away — reconnecting…' : 'no host at this address — is `npm run serve` running?');
      }
    },
  });

  // a command refused here (down): the refusal the page shapes for a local refusal (proto/cmd.js refusalOf), so the place comes from
  // its verb row's widget (refusals.js route), as a host refusal's does
  const refusedHere = (msg) => cmd.refusalOf(msg.type, msg.action ?? null, cmd.NOT_CONNECTED);
  // true when sent; false when refused here. The refusal goes to onRefused unless the caller reports it itself (`{report: false}`: cmd.run,
  // which hands it to the card the press came from, else the page sink): one reporter for a command, never two
  function send(msg, { report = true } = {}) {
    if (line.send(msg))
      return true;
    if (report)
      onRefused(refusedHere(msg)); // commands while down are refused, not queued
    return false;
  }
  return {
    send,
    up: line.up,
    /** this tab's line to the hub at `port` (a sibling: hubtarget.js); its hello rebuilds what the page shows, as a reconnect's does.
     * The frames and ordered messages the old hub's line still held are dropped, not handed on (hwc's retarget only resets the pacer, which flushes) */
    retarget(port) {
      hubTarget.set(port);
      pacer.drop();
      line.retarget(hubTarget.wsUrl(query));
    },
  };
}
