// The control page's line to the host (host/server.py /ws): the page is the
// operator's panel, the host the only controller. It sends the host's
// commands ({type: mode|stream|move|script|stopScript}) and the simulated
// world's actions ({type: sim, action}), and hands on what comes back:
// hello (on every connect: this page's id `you`, rates, drive limits,
// scripts, the session's mode), frames (hwc/1: t, q, base.pose, mode, paused, k at the top, then {host, sim}), and for this page's
// own commands only, planned moves, the sliders' ranges, the pitcher's
// previews and refusals ({re: the command's type, action (a sim's), message});
// errors and throws are the session's or the world's (every page). The line itself (dial, redial,
// the silence watchdog, ordering) is hwc's (hwc/operator/link.js); this file adds the lease URL
// (role=gui: host/session/leasing.py) and the dispatch by message type. Frames are handed on at the host's
// pace by makeHandOn (playout.js). A handler that throws is logged and costs its own message only.
import { makeLink as makeHwcLink } from 'hwc/operator/link.js';
import { makeHandOn } from './playout.js';
import { rowOf } from './verbmsg.js';

export function makeLink({ onHello = (..._a) => {}, onFrame = (..._a) => {}, onPlan = (..._a) => {}, onRanges = (..._a) => {},
  onRefused = (..._a) => {}, onError = (..._a) => {}, onDown = (..._a) => {}, onOpen = (..._a) => {}, onWarming = (..._a) => {},
  onThrow = (..._a) => {}, onPreview = (..._a) => {}, onReadiness = (..._a) => {}, onCal = (..._a) => {}, onTrial = (..._a) => {}, onRecorded = (..._a) => {},
  now = () => performance.now() } = {}) {
  // role=gui: a person's page (host/session/leasing.py: with this server's own Origin, which a browser sends, it may take the lease)
  const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?progress=1&role=gui`;
  // the page's clock is in seconds for makeHandOn (its delay and base are in s)
  const line = makeHwcLink({
    url, now,
    playout: (deliver) => makeHandOn(deliver, () => performance.now() / 1000),
    onHello, onFrame,
    onMessage: (m) => { // what is not a frame is handled in its place among them (hwc orders it after the frames sent before it)
      if (m.type === 'warming') onWarming(m); // while the host builds its session (?progress=1), before the hello
      else if (m.type === 'planned') onPlan(m);
      else if (m.type === 'ranges') onRanges(m);
      else if (m.type === 'refused') onRefused(m);
      else if (m.type === 'error') onError(m);
      else if (m.type === 'throw') onThrow(m.throw); // every page's: a throw let go, with the host's arc
      else if (m.type === 'preview') onPreview(m.throw); // this page's aim, solved by the host
      else if (m.type === 'readiness') onReadiness(m); // which modes may run now, anew
      else if (m.type === 'cal' || m.type === 'calrun') onCal(m); // the Calibrate tab's reads and writes' replies (calibrate/panel.js)
      else if (m.type === 'trial') onTrial(m); // a real trial's end: its stage, mode, how it ended and whether its evidence passed
      else if (m.type === 'recorded') onRecorded(m); // a script's recording is written (name, samples, how its run ended)
    },
    // ever: a line has been up (a failed redial is not "no host")
    onState: (s, ever) => {
      if (s === 'up') onOpen(); // until the hello: the session may be building
      else onDown(ever ? 'the host went away — reconnecting…' : 'no host at this address — is `npm run serve` running?');
    },
  });

  // a command refused here (down) answers as the host does: its type, its action when it has one, and its verb row's widget (the place: refusals.js route)
  const refusedHere = (msg) => {
    const widget = rowOf(msg.type, msg.action ?? null)?.widget;
    return { re: msg.type, ...(msg.action !== undefined ? { action: msg.action } : {}), ...(widget ? { widget } : {}), message: 'not connected to the host: not sent' };
  };
  function send(msg) {
    if (!line.send(msg)) onRefused(refusedHere(msg)); // commands while down are refused, not queued
  }
  return {
    send,
    sim: (action, extra = {}) => send({ type: 'sim', action, ...extra }),
    up: line.up,
  };
}
