// The monitor page's entry (web/index.html): the real machine, watched read-only. Its one socket is /ws/monitor (host/tools/monitorfeed.py:
// the hub serving this page relays the real hub's frames one way); this page never sends on it, and imports no command module (CLAUDE.md
// rule 6, tests/test_repo_rules.py). The toggle turns the watching on or off (off: the socket closes, and with the last page the hub's own
// connection to the real hub); its choice is kept in this browser. The 3D view draws the platform where the host's frame says (its pose
// and joints: no IK in the page).
import { boot } from '../shared/boot.js';
import { monitorView } from './view.js';
import { monitorPage } from './render.js';
import { RECONNECT_MS, applyClose, applyOpen, applyText, applyToggle, newFeedState } from './feed.js';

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

// the feed state machine (feed.js: link, the relay's state/why/source, hello, words, frame, broken-frame count)
let st = newFeedState(readOn());
let ws = null, rate = 0, count = 0, countAt = performance.now();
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
  if (!st.feed.on || ws)
    return;
  const sock = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/monitor`);
  ws = sock;
  sock.onopen = () => {
    st = applyOpen(st);
    changed();
  };
  sock.onmessage = (e) => {
    if (ws !== sock)
      return;
    const r = applyText(st, e.data, performance.now());
    st = r.state;
    if (r.isFrame)
      count++;
    changed();
  };
  sock.onclose = () => {
    if (ws !== sock)
      return; // a socket this page already let go (the toggle)
    ws = null;
    st = applyClose(st);
    changed();
    retry = setTimeout(connect, RECONNECT_MS);
  };
}

function setOn(on) {
  st = applyToggle(st, on);
  writeOn(on);
  if (on)
    connect();
  else {
    clearTimeout(retry);
    const s = ws;
    ws = null;
    s?.close();
  }
  changed();
}
toggle.addEventListener('click', () => setOn(!st.feed.on));

function paintFeedLine(v) {
  toggle.dataset.on = String(st.feed.on);
  toggle.textContent = st.feed.on ? 'Monitor on' : 'Monitor off';
  toggle.title = st.feed.on ? 'Stop watching (closes this page\'s feed)' : 'Watch the real machine';
  const where = st.feed.source ? st.feed.source.replace(/^wss?:\/\//, '').replace(/\/ws$/, '') : 'the real hub';
  const broken = st.bad ? ` · ${st.bad} broken frame${st.bad === 1 ? '' : 's'} dropped` : '';
  feedLine.dataset.state = v.feed?.state ?? 'live';
  feedLine.textContent = v.feed ? `${v.feed.title}${v.feed.why ? ` · ${v.feed.why}` : ''}${broken}`
    : `Live from ${where} · ${rate.toFixed(0)} frames/s${broken}`;
}

function paint(now, age) {
  dirty = false;
  painted = now;
  const v = monitorView({ feed: st.feed, hello: st.hello, frame: st.frame, age, words: st.words });
  page.paint(v, st.words);
  paintFeedLine(v);
  document.body.dataset.feed = v.feed?.state ?? 'live'; // (web/look/monitor.css dims what is not now by it)
  if (drawn && st.frame?.q?.length === 36 && st.feed.on) {
    const joints = [0, 1, 2, 3, 4, 5].map((i) => st.frame.q.slice(i * 6, i * 6 + 6));
    drawn.place(st.frame.base.pose, joints);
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
  const age = st.frame ? (now - st.at) / 1000 : Infinity;
  if (dirty || (st.frame && age > 1 && now - painted > SLOW_MS))
    paint(now, age);
  // a held frame's age keeps moving (stale after STALE_S): look again at the slow cadence, not every animation frame
  if (st.frame)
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
if (st.feed.on)
  connect();
wake();
