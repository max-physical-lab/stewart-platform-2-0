// The control page's line to the host (host/server.py /ws): the page is the
// operator's panel, the host the only controller. It sends the host's
// commands ({type: mode|stream|move|script|stopScript}) and the simulated
// world's actions ({type: sim, action}), and hands on what comes back:
// hello (on every connect: this page's id `you`, rates, drive limits,
// scripts, the session's mode), frames (hwc/1: t, q, base.pose, mode, paused, k at the top, then {host, sim}), and for this page's
// own commands only, planned moves, the sliders' ranges, the pitcher's
// previews and refusals ({re: the command's type, action (a sim's), message});
// errors and throws are the session's or the world's (every page). A lost
// connection is retried every RETRY_MS; commands sent while it is down are
// dropped (reported as refused). A line that dies without closing (WiFi gone,
// a laptop asleep) says nothing: past SILENT_MS without a message while the
// session runs it is dropped and redialled — not before the hello (the server
// may be building the session, seconds) nor while paused (no frames come: the
// server's WebSocket heartbeat finds a dead page its side, host/server.py). Frames are handed on at the host's pace
// (playout.js: over WiFi they come in bursts), checked every animation
// frame; in a hidden tab (no animation frames) as they come. The host's other
// messages (planned, ranges, refused, error, throw, preview, trial, recorded) are handled in
// their place among the frames (play.after); a handler that throws is logged
// and costs its own message only. A line lost shows what it had sent first. While the host
// builds its session (seconds after a restart) it says where the build is
// (warming, hwc.serve.warming: asked for with ?progress=1), before the hello.
import { makePlayout } from './playout.js';

const RETRY_MS = 1000;
const SILENT_MS = 4000; // frames come at ~60 Hz while the session runs; a rebuild holds them ~1–2 s

export function makeLink({ onHello = (..._a) => {}, onFrame = (..._a) => {}, onPlan = (..._a) => {}, onRanges = (..._a) => {},
  onRefused = (..._a) => {}, onError = (..._a) => {}, onDown = (..._a) => {}, onOpen = (..._a) => {}, onWarming = (..._a) => {},
  onThrow = (..._a) => {}, onPreview = (..._a) => {}, onReadiness = (..._a) => {}, onCal = (..._a) => {}, onTrial = (..._a) => {}, onRecorded = (..._a) => {}, now = () => performance.now() } = {}) {
  // role=gui: a person's page (host/leasing.py: with this server's own Origin, which a browser sends, it may take the lease: U2)
  const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?progress=1&role=gui`;
  // heard: the last message; still: no frames due; ever: a line has been up (a failed redial is not "no host")
  let ws = null, up = false, ever = false, ticking = false, heard = 0, still = true;
  // a handler that throws costs its own message, not the line: the frames behind it, and the animation frame that hands them on, go on
  const guard = (fn) => (m) => { try { fn(m); } catch (e) { console.error(e); } };
  const frame = guard(onFrame);
  const play = makePlayout(frame, () => performance.now() / 1000);
  const tick = () => {
    try { play.tick(); } finally { ticking = play.held() > 0; if (ticking) requestAnimationFrame(tick); }
  };
  document.addEventListener('visibilitychange', () => { if (document.hidden) play.flush(); });
  // what is not a frame is handled in its place among them: after the frames the host sent before it
  const inOrder = (fn) => (m) => { const run = () => guard(fn)(m); if (document.hidden) run(); else play.after(run); };
  const [plan, ranges, refused, error, thrown, preview, readiness, cal, trial, recorded] =
    [onPlan, onRanges, onRefused, onError, onThrow, onPreview, onReadiness, onCal, onTrial, onRecorded].map(inOrder);

  function connect() {
    const s = ws = new WebSocket(url);
    s.onopen = () => { up = ever = true; still = true; onOpen(); }; // until the hello: the session may be building
    s.onmessage = ({ data }) => {
      const m = JSON.parse(data);
      heard = now();
      if (m.type === 'frame') {
        still = !!m.paused;
        if (document.hidden) { frame(m); return; }
        play.push(m);
        if (!ticking) { ticking = true; requestAnimationFrame(tick); }
      } else if (m.type === 'hello') { still = false; play.reset(); onHello(m); }
      else if (m.type === 'warming') onWarming(m);
      else if (m.type === 'planned') plan(m);
      else if (m.type === 'ranges') ranges(m);
      else if (m.type === 'refused') refused(m);
      else if (m.type === 'error') error(m);
      else if (m.type === 'throw') thrown(m.throw); // every page's: a throw let go, with the host's arc
      else if (m.type === 'preview') preview(m.throw); // this page's aim, solved by the host
      else if (m.type === 'readiness') readiness(m); // which modes may run now (08 §4.3), anew
      else if (m.type === 'cal' || m.type === 'calrun') cal(m); // the Calibrate tab's reads and writes' replies (calibrate/panel.js)
      else if (m.type === 'trial') trial(m); // a real trial's end: its stage, mode, how it ended and whether its evidence passed
      else if (m.type === 'recorded') recorded(m); // a script's recording is written (name, samples, how its run ended)
    };
    s.onclose = () => { if (s === ws) lost(); };
  }
  function lost() { // this line is over (closed, or silent): another is dialled
    const s = ws;
    ws = null;
    up = false;
    s.onclose = null;
    if (s.readyState < 2) s.close(); // a silent one: its close may never complete, it is not waited for
    play.flush(); // what it sent is shown before "offline" is, not over it
    onDown(ever ? 'the host went away — reconnecting…' : 'no host at this address — is `npm run serve` running?');
    setTimeout(connect, RETRY_MS);
  }
  setInterval(() => { if (up && !still && now() - heard > SILENT_MS) lost(); }, 1000);
  connect();

  function send(msg) {
    if (!up) { onRefused({ re: msg.type, message: 'not connected to the host: not sent' }); return; }
    ws.send(JSON.stringify(msg));
  }
  return {
    send,
    sim: (action, extra = {}) => send({ type: 'sim', action, ...extra }),
    up: () => up,
  };
}
