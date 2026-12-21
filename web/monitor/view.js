// The monitor's view of the real machine (web/index.html): pure, no DOM, no socket. Everything it says of the machine is the host's
// (frame.board's state, hello.boardStates' words: host/safety/boardstate.py, the one table and the one rule); this file only lays it
// out. The feed is the monitor's own layer, above the machine's: off (the toggle), connecting, the real hub away, or its frames late.

import { crankDeg, crankRate, crankSense } from '../shared/crank.js';
import { RECONNECT_MS } from './feed.js';

export const STALE_S = 2; // s without a frame: what is shown is no longer now

// The feed's own states (the monitor's, not the machine's): the toggle, this page's socket to the hub serving it, the relay's
// `monitor` messages (host/tools/monitorfeed.py: connecting, up, down) and the frames' arrival.
export const FEED = {
  off: { title: 'Monitor off', tone: 'down', means: 'this page receives nothing (the toggle): the machine is not watched from here', next: 'turn the monitor on' },
  connecting: { title: 'Connecting', tone: 'cool', means: 'this hub is opening its feed from the real hub', next: 'wait' },
  page_lost: { title: 'This hub unreachable', tone: 'alarm', means: `this page lost the hub that serves it: it reconnects every ${RECONNECT_MS / 1000} s`, next: 'check that hub (on felix: com.stewart2.sim)' },
  hub_down: { title: 'Real hub unreachable', tone: 'alarm', means: 'the real hub (:8731) does not answer this hub: its server is down or restarting', next: 'check com.stewart2.real on felix' },
  stale: { title: 'Feed stalled', tone: 'warn', means: `no frame for over ${STALE_S} s: what is shown is the last one`, next: 'wait; check the real hub' },
};

// feed: {on, link: this page's socket (opening, open, lost), state: the relay's (connecting, up, down), why, source}; hello: the real
// hub's (null until it comes); frame: its newest (null until one); age: s since it came
// words: the last boardStates seen (the states' vocabulary is not the machine's state: kept while the feed is off or down)
// -> {feed: null | {state, ...FEED[state], why}, banner, layers, legs, facts}
export function monitorView({ feed, hello, frame, age, words = null }) {
  const table = hello?.boardStates ?? words ?? { layers: [], states: {} };
  const feedState = feedOf(feed, frame, age);
  const board = frame?.board ?? null;
  return {
    feed: feedState,
    banner: feedState && feedState.state !== 'stale' ? feedState : bannerOf(board, table),
    layers: layersOf(board, table, !!feedState && feedState.state !== 'stale'),
    legs: legsOf(frame, board, hello),
    facts: factsOf(hello, frame),
  };
}

function feedOf(feed, frame, age) {
  const at = (state, why = null) => ({ state, ...FEED[state], why });
  if (!feed.on)
    return at('off');
  if (feed.link === 'lost')
    return at('page_lost');
  if (feed.link !== 'open')
    return at('connecting', 'opening this page\'s feed');
  if (feed.state === 'down')
    return at('hub_down', feed.why);
  if (feed.state !== 'up')
    return at('connecting', feed.why);
  if (!frame)
    return at('connecting', 'waiting for the first frame');
  if (age > STALE_S)
    return at('stale', `last frame ${age.toFixed(1)} s ago`);
  return null;
}

function bannerOf(board, table) {
  if (!board)
    return { state: null, title: '–', tone: 'down', means: '', next: '', why: null, legs: [] };
  const s = table.states[board.state] ?? { title: board.state, tone: 'alarm', means: 'a state this page has no words for', next: '' };
  return { state: board.state, title: s.title, tone: s.tone, means: s.means, next: s.next, why: board.why, legs: board.legs ?? [], layer: s.layer };
}

// each layer, top first: passed ('ok': its checks hold), the one the state is in ('here'), or below it ('unjudged': it means nothing
// while a layer above is not through); `states`: the layer's states (STATES' order), each {key, title, here}
function layersOf(board, table, blind) {
  const at = board ? table.states[board.state]?.layer : null;
  const here = blind || !at ? -1 : table.layers.indexOf(at);
  return table.layers.map((layer, i) => {
    const states = Object.entries(table.states).filter(([, s]) => s.layer === layer)
      .map(([key, s]) => ({ key, title: s.title, tone: s.tone, here: i === here && key === board?.state }));
    const mark = here < 0 ? 'unjudged' : i < here ? 'ok' : i === here ? 'here' : 'unjudged';
    return { layer, mark, states };
  });
}

// the six legs: the drive's state, the crank in the pages' θ (deg: 0 out, 90 up; web/shared/crank.js) and its rate (deg/s)
function legsOf(frame, board, hello) {
  const h = frame?.host;
  const drives = h?.power?.drives ?? [];
  const named = new Set(board?.legs ?? []);
  const sense = hello?.crank ? crankSense(hello.crank) : null; // (no hello yet, or no crank limits: the sense is unknown, so no angle is shown)
  const rest = Number.isFinite(hello?.restDeg) ? hello.restDeg : null; // (a hello without restDeg: no angle from a guessed rest)
  return [0, 1, 2, 3, 4, 5].map((i) => ({
    leg: i, drive: drives[i] ?? null,
    crankDeg: sense && rest != null ? crankDeg(h?.q, i, sense, rest) : null, speedDps: sense ? crankRate(h?.qd, i, sense) : null, named: named.has(i),
  }));
}

function factsOf(hello, frame) {
  return [['machine', machineFacts(hello?.machineInfo ?? {}, frame?.machine ?? {})], ['host', hostFacts(frame ?? {})], ['link', linkFacts(frame?.host?.link ?? {})]];
}

const machineFacts = (info, m) => [['kind', info.kind], ['device', m.device ?? info.device], ['serial', m.sn], ['serial link', m.link],
  ['build', info.build?.slice(0, 8)], ['calibration rev', info.calibration?.rev]];

function hostFacts(frame) {
  const h = frame.host ?? {};
  const driver = frame.lease?.who ?? (frame.driver == null ? 'nobody' : `page #${frame.driver}`);
  return [['mode', h.mode], ['driven by', frame.host ? driver : null], ['recording', frame.host ? (h.recording ? 'yes' : 'no') : null], ['late frames', h.late_frames]];
}

const linkFacts = (link) => [['status frames', link.status], ['missed', link.missed], ['bad', link.bad], ['losses', link.losses],
  ['reconnects', link.reconnects], ['max gap (s)', link.max_gap]];
