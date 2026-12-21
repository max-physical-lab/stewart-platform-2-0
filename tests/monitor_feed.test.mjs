// The monitor page's socket state machine, pure (web/monitor/feed.js): web/monitor/main.js only wires the socket to it.
// A broken (unparseable) relayed frame is counted, never silently skipped; a lost real hub clears its hello/frame
// so nothing of it is shown as if current.
import assert from 'node:assert/strict';
import test from 'node:test';
import { RECONNECT_MS, applyClose, applyOpen, applyText, applyToggle, newFeedState } from '../web/monitor/feed.js';
import { FEED } from '../web/monitor/view.js';

const J = (o) => JSON.stringify(o);

test('the reconnect delay is the one named 2 s policy', () => {
  assert.equal(RECONNECT_MS, 2000);
});

test('the page_lost words take their interval from RECONNECT_MS, not a second copy', () => {
  assert.match(FEED.page_lost.means, new RegExp(`reconnects every ${RECONNECT_MS / 1000} s`));
});

test('open marks the link open; a frame message lands with its arrival time', () => {
  let s = applyOpen(newFeedState(true));
  assert.equal(s.feed.link, 'open');
  const frame = { type: 'frame', host: {}, q: [] };
  const r = applyText(s, J(frame), 1234);
  assert.equal(r.isFrame, true);
  assert.deepEqual(r.state.frame, frame);
  assert.equal(r.state.at, 1234);
  assert.equal(r.state.bad, 0);
});

test('a broken frame is counted and changes nothing else', () => {
  let s = applyText(newFeedState(true), J({ type: 'frame', host: {} }), 100).state;
  const r = applyText(s, 'not json{', 200);
  assert.equal(r.isFrame, false);
  assert.equal(r.state.bad, 1);
  assert.deepEqual(r.state.frame, s.frame);
  assert.equal(r.state.at, s.at);
  assert.equal(applyText(r.state, 'still not json', 300).state.bad, 2);
});

test('a monitor down message clears hello and frame; an up one keeps the feed words', () => {
  let s = applyText(newFeedState(true), J({ type: 'hello', boardStates: { layers: [], states: {} } }), 0).state;
  s = applyText(s, J({ type: 'frame', host: {} }), 1).state;
  s = applyText(s, J({ type: 'monitor', state: 'down', why: 'gone', source: 'wss://h' }), 2).state;
  assert.equal(s.feed.state, 'down');
  assert.equal(s.feed.why, 'gone');
  assert.equal(s.hello, null);
  assert.equal(s.frame, null);
  assert.deepEqual(s.words, { layers: [], states: {} }, 'the last board words are kept while down');
});

test('close marks the link lost and clears the machine; a fresh hello replaces the words', () => {
  let s = applyText(newFeedState(true), J({ type: 'hello', boardStates: { layers: ['a'], states: {} } }), 0).state;
  s = applyText(s, J({ type: 'frame', host: {} }), 1).state;
  s = applyClose(s);
  assert.equal(s.feed.link, 'lost');
  assert.equal(s.feed.state, 'connecting');
  assert.equal(s.hello, null);
  assert.equal(s.frame, null);
  s = applyText(s, J({ type: 'hello', boardStates: { layers: ['b'], states: {} } }), 2).state;
  assert.deepEqual(s.words, { layers: ['b'], states: {} });
});

test('toggle off resets the feed and clears the machine; toggle on reopens from connecting', () => {
  let s = applyText(newFeedState(true), J({ type: 'frame', host: {} }), 0).state;
  s = applyToggle(s, false);
  assert.equal(s.feed.on, false);
  assert.equal(s.frame, null);
  s = applyToggle(s, true);
  assert.equal(s.feed.on, true);
  assert.equal(s.feed.link, 'opening');
  assert.equal(s.feed.state, 'connecting');
});
