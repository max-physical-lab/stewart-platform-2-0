// The monitor page's entry (web/index.html): the real machine, watched read-only. Its one socket is /ws/monitor (host/tools/monitorfeed.py:
// the hub serving this page relays the real hub's frames one way); this page never sends on it, and imports no command module (CLAUDE.md
// rule 6, tests/test_repo_rules.py). The toggle turns the watching on or off (off: the socket closes, and with the last page the hub's own
// connection to the real hub); its choice is kept in this browser. The 3D view draws the platform where the host's frame says (its pose
// and joints: no IK in the page).
import { boot } from '../shared/boot.js';
import { monitorView } from './view.js';
import { monitorPage } from './render.js';

const KEY = 'sp2-monitor-on';
const readOn = () => {
  try {
  return localStorage.getItem(KEY) !== 'off';
} catch {
  return true;
}
};
const writeOn = (on) => {
  try {
  localStorage.setItem(KEY, on ? 'on' : 'off');
} catch { /* private window: this page's only */ }
};

const page = monitorPage(document.getElementById('panels'));
const toggle = document.getElementById('toggle');
const feedLine = document.getElementById('feed');
const status = document.getElementById('status');

// link: this page's socket (opening, open, lost); state, why, source: the relay's last `monitor` message
let feed = { on: readOn(), link: 'opening', state: 'connecting', why: null, source: null };
let hello = null, words = null, frame = null, at = 0, ws = null, rate = 0, count = 0, countAt = performance.now();
let drawn = null, dirty = true, retry = null, painted = 0, raf = 0, slow = 0;
const SLOW_MS = 250; // a stalled feed's age is repainted this often, not every animation frame

// Nothing is drawn, and no animation frame is asked for, until something changed: a message, the toggle, a socket's state (changed),
// or a frame held whose age moves on (the slow timer). Off, or on with no frame, the page is idle.
const wake = () => {
  raf ||= requestAnimationFrame(tick);
};
const changed = () => {
  dirty = true;
  wake();
};

function connect() {
  clearTimeout(retry);
  if (!feed.on || ws)
    return;
  const sock = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/monitor`);
  ws = sock;
  sock.onopen = () => {
    feed = { ...feed, link: 'open' };
    changed();
  };
  sock.onmessage = (e) => {
    if (ws !== sock)
      return;
    let m;
    try {
      m = JSON.parse(e.data);
    } catch {
      return;
    } // (the relay passes the real hub's frames unparsed: a broken one is skipped)
    if (m.type === 'monitor') {
      feed = { ...feed, state: m.state, why: m.why, source: m.source };
      if (m.state !== 'up') {
        hello = null;
        frame = null;
      } // the real hub lost: nothing of it is shown as if current
    } else if (m.type === 'hello') {
      hello = m;
      words = m.boardStates ?? words;
    }
    else if (m.type === 'frame') {
      frame = m;
      at = performance.now();
      count++;
    }
    changed();
  };
  sock.onclose = () => {
    if (ws !== sock)
      return; // a socket this page already let go (the toggle)
    ws = null;
    feed = { ...feed, link: 'lost', state: 'connecting', why: null };
    hello = null;
    frame = null;
    changed();
    retry = setTimeout(connect, 2000);
  };
}

function setOn(on) {
  feed = { ...feed, on, link: 'opening', state: 'connecting', why: null };
  writeOn(on);
  if (on)
    connect();
  else {
    clearTimeout(retry);
    const s = ws;
    ws = null;
    s?.close();
    hello = null;
    frame = null;
  }
  changed();
}
toggle.addEventListener('click', () => setOn(!feed.on));

function paintFeedLine(v) {
  toggle.dataset.on = String(feed.on);
  toggle.textContent = feed.on ? 'Monitor on' : 'Monitor off';
  toggle.title = feed.on ? 'Stop watching (closes this page\'s feed)' : 'Watch the real machine';
  const where = feed.source ? feed.source.replace(/^wss?:\/\//, '').replace(/\/ws$/, '') : 'the real hub';
  feedLine.dataset.state = v.feed?.state ?? 'live';
  feedLine.textContent = v.feed ? `${v.feed.title}${v.feed.why ? ` · ${v.feed.why}` : ''}`
    : `Live from ${where} · ${rate.toFixed(0)} frames/s`;
}

function paint(now, age) {
  dirty = false;
  painted = now;
  const v = monitorView({ feed, hello, frame, age, words });
  page.paint(v, words);
  paintFeedLine(v);
  document.body.dataset.feed = v.feed?.state ?? 'live'; // (web/look/monitor.css dims what is not now by it)
  if (drawn && frame?.q?.length === 36 && feed.on) {
    const joints = [0, 1, 2, 3, 4, 5].map((i) => frame.q.slice(i * 6, i * 6 + 6));
    drawn.place(frame.base.pose, joints);
  }
}

function tick(now) {
  raf = 0;
  if (now - countAt >= 1000) {
    rate = (count * 1000) / (now - countAt);
    count = 0;
    countAt = now;
    dirty = true;
  }
  const age = frame ? (now - at) / 1000 : Infinity;
  if (dirty || (frame && age > 1 && now - painted > SLOW_MS))
    paint(now, age);
  // a held frame's age keeps moving (stale after STALE_S): look again at the slow cadence, not every animation frame
  if (frame)
    slow ||= setTimeout(() => {
    slow = 0;
    wake();
  }, SLOW_MS);
}

boot(document.getElementById('view'), status, { coalesce: true, display: true })
  .then((ctx) => {
    drawn = ctx.kin;
    status.textContent = '';
    changed();
  })
  .catch((e) => {
    status.textContent = `3D view: ${e.message}`;
  });
if (feed.on)
  connect();
wake();
