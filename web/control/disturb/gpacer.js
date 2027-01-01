// The stream's pacing for one press (gesture.js owns the press): at most one stream a timing.gesture.send, the last one always,
// and the same vector again on a beat while the hand rests (the host lets a stream go after its TTL of silence). Its state is its
// own: the queued vector, when the last one went, the timer and the beat. hand(make) sends a built message; a refusal is the
// gesture's (sendBuilt), so the pacer neither counts nor ends anything.
import { policy } from 'hwc/control/policy.js';
import { timing } from '../timing.js';
import { streamMsg } from './gmodel.js';

export function makePacer(hand) {
  let timer = 0, beat = 0, queued = null, lastSent = 0;
  function flush() { // the newest vector, if one waits
    timer = 0;
    if (queued) {
      hand(() => streamMsg(queued));
      queued = null;
      lastSent = performance.now();
    }
  }
  return {
    push(vec) { // the vector now: sent at once if the last send is old enough, else at its time (one timer, the last vector)
      queued = vec;
      const wait = timing.gesture.send - (performance.now() - lastSent);
      if (wait <= 0)
        flush();
      else if (!timer)
        timer = policy.after(flush, wait);
    },
    beat(fn) {
      beat = policy.every(fn, timing.gesture.beat);
    },
    pending: () => queued, // the vector not yet sent (a release sends it)
    stop() { // the stream ends here: its timer and beat go, and nothing waits
      policy.clear(timer);
      policy.clear(beat);
      timer = beat = 0;
      queued = null;
    },
  };
}
