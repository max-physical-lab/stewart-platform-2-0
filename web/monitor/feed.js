// The monitor page's socket state machine, pure (no DOM, no socket): the relay's messages (host/tools/monitorfeed.py:
// `monitor` connecting/up/down, then the real hub's `hello` and `frame`s) folded into the feed state monitorView reads
// (view.js). main.js only wires the socket events to these steps. A frame that does not parse (the relay passes the real
// hub's frames unparsed) is counted in `bad` and dropped: the feed line says how many, never a silent skip. When the
// real hub is lost (a `down`, or this page's socket closes) its hello and frame are cleared, so nothing of it is shown
// as if current; the last board words (`words`) are kept, as view.js expects while the feed is down.

export const RECONNECT_MS = 2000; // this page's socket retry after a close (the feed line's page_lost words say the same, view.js FEED)

/** {feed, hello, words, frame, at, bad}: feed is view.js's input; at is the last frame's arrival (performance.now()); bad counts unparseable frames */
export const newFeedState = (on) => ({ feed: { on, link: 'opening', state: 'connecting', why: null, source: null }, hello: null, words: null, frame: null, at: 0, bad: 0 });

export const applyOpen = (s) => ({ ...s, feed: { ...s.feed, link: 'open' } });

export const applyClose = (s) => ({ ...s, feed: { ...s.feed, link: 'lost', state: 'connecting', why: null }, hello: null, frame: null });

export function applyToggle(s, on) {
  const base = { ...s, feed: { ...s.feed, on, link: 'opening', state: 'connecting', why: null } };
  return on ? base : { ...base, hello: null, frame: null };
}

/** one relayed text -> {state, isFrame}: a parse failure only bumps `bad` */
export function applyText(s, text, now) {
  let m;
  try {
    m = JSON.parse(text);
  } catch {
    return { state: { ...s, bad: s.bad + 1 }, isFrame: false };
  }
  if (m.type === 'monitor') {
    const down = m.state !== 'up';
    return { state: { ...s, feed: { ...s.feed, state: m.state, why: m.why, source: m.source }, ...(down ? { hello: null, frame: null } : {}) }, isFrame: false };
  }
  if (m.type === 'hello')
    return { state: { ...s, hello: m, words: m.boardStates ?? s.words }, isFrame: false };
  if (m.type === 'frame')
    return { state: { ...s, frame: m, at: now }, isFrame: true };
  return { state: s, isFrame: false };
}
