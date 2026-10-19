// The control page's line to the host (host/server.py /ws): the page is the
// operator's panel, the host the only controller. It sends the host's
// commands ({type: mode|stream|move|script|stopScript}) and the simulated
// world's actions ({type: sim, action}), and hands on what comes back:
// hello (on every connect: this page's id `you`, rates, drive limits,
// scripts, the session's mode), frames ({host, sim}), and for this page's
// own commands only, planned moves, the sliders' ranges, the pitcher's
// previews and refusals ({re: the command's type, action (a sim's), message});
// errors and throws are the session's or the world's (every page). A lost
// connection is retried every RETRY_MS; commands sent while it is down are
// dropped (reported as refused). Frames are handed on at the host's pace
// (playout.js: over WiFi they come in bursts), checked every animation
// frame; in a hidden tab (no animation frames) as they come. While the host
// builds its session (seconds after a restart) it says where the build is
// (warming, host/warming.py: asked for with ?progress=1), before the hello.
import { makePlayout } from './playout.js';

const RETRY_MS = 1000;

export function makeLink({ onHello = () => {}, onFrame = () => {}, onPlan = () => {}, onRanges = () => {},
  onRefused = () => {}, onError = () => {}, onDown = () => {}, onOpen = () => {}, onWarming = () => {},
  onThrow = () => {}, onPreview = () => {} } = {}) {
  const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?progress=1`;
  let ws = null, up = false, ticking = false;
  const play = makePlayout((f) => onFrame(f), () => performance.now() / 1000);
  const tick = () => { play.tick(); ticking = play.held() > 0; if (ticking) requestAnimationFrame(tick); };
  document.addEventListener('visibilitychange', () => { if (document.hidden) play.flush(); });

  function connect() {
    const s = ws = new WebSocket(url);
    s.onopen = () => { up = true; onOpen(); };
    s.onmessage = ({ data }) => {
      const m = JSON.parse(data);
      if (m.type === 'frame') {
        if (document.hidden) { onFrame(m); return; }
        play.push(m);
        if (!ticking) { ticking = true; requestAnimationFrame(tick); }
      } else if (m.type === 'hello') { play.reset(); onHello(m); }
      else if (m.type === 'warming') onWarming(m);
      else if (m.type === 'planned') onPlan(m);
      else if (m.type === 'ranges') onRanges(m);
      else if (m.type === 'refused') onRefused(m);
      else if (m.type === 'error') onError(m);
      else if (m.type === 'throw') onThrow(m.throw); // every page's: a throw let go, with the host's arc
      else if (m.type === 'preview') onPreview(m.throw); // this page's aim, solved by the host
    };
    s.onclose = () => {
      if (s !== ws) return;
      const was = up;
      up = false;
      onDown(was ? 'the host went away — reconnecting…' : 'no host at this address — is `npm run serve` running?');
      setTimeout(connect, RETRY_MS);
    };
  }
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
