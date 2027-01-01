// The Recorder's playback ("4D video"): a recorded run plays in this page, through the page's own pipeline with only the source swapped. The frames are the
// host's (frames.js, from host/served/playframe.py), the clock is hw-console's replay player (hwc player module: play, pause, seek, speed), and each frame it lands on
// goes to the bus's view steps (bus.show: the plate, the instruments' readouts, the time charts: the same code that draws a live frame). Meanwhile the live
// frames still follow the host (power, lease), the gate locks every control but a stop and the data verbs (state.playback: the gate's `playback` fact: the one place), and
// this bar says so and leaves. The orbit camera is not touched: it is free.
import { makePlayer } from 'hwc/replay/player.js';
import { log } from 'hwc/control/plain.js';
import { playbar } from './bar.js';
import { history, loadFrames, runOf } from './frames.js';

/** What the page shows besides a recording (body[data-replaying], web/look/playback.css): null, none plays; 'alone', only the recording; 'powered', the Machine
 *  window too, for its E-stop: the machine may move, and every power word but `off` may hold power. @param {{ playback: any, power: string }} s */
export const replaying = (s) => (s.playback == null ? null : s.power === 'off' ? 'alone' : 'powered');

/** @param {{ bus: any, store: any, feed: any, origin: () => string, say: (text: string) => void, hooks: { enter: () => void, exit: () => void }, load?: typeof loadFrames }} o */
export function makePlayback({ bus, store, feed, origin, say, hooks, load = loadFrames }) {
  let doc = null, last = -1;
  const draw = (s) => {
    const i = doc && s.t >= doc.frames.at(-1).t ? doc.frames.length - 1 : s.i; // (the player's `i` is the sample before the time: at the end, the last one)
    const f = doc?.frames[i];
    if (f && i !== last) {
      last = i;
      bus.show(f);
    } // a sample once: the clock ticks faster than the frames come (the charts take each frame once)
    bar.at(s.t);
    if (s.ended)
      bar.playing(false);
  };
  const player = makePlayer(draw, { onError: (e) => {
    log('playback', e.message);
    say('Playback stopped');
    exit();
  } });
  const bar = playbar({
    play: () => {
      player.play();
      bar.playing(player.playing());
    }, pause: () => {
      player.pause();
      bar.playing(false);
    },
    seek, jump: (ds) => seek(player.now() + ds), speed: (k) => player.speed(k), exit: () => exit(),
  });
  /** to time `s` (clamped to the run): the time charts are refilled with the history before it, then the frame itself is drawn */
  function seek(s) {
    if (!doc)
      return;
    const t = Math.min(doc.T, Math.max(0, s)), i = doc.frames.findLastIndex((f) => f.t <= t);
    feed.clear();
    for (const f of history(doc, Math.max(0, i), feed.span()))
      bus.show(f);
    last = -1;
    player.seek(t);
  }
  let asked = 0; // the last press of Play
  /** play run `name` (of the hub this page's line is on): false, and said, when it cannot be */
  async function enter(name) {
    const ask = ++asked;
    let got;
    try {
      got = await load(origin(), name);
    } catch (e) {
      log(`playback ${name}`, e.message);
      if (ask === asked)
        say('Couldn\'t open the recording');
      return false;
    }
    if (ask !== asked)
      return false; // (another recording was asked for while this one was read: the last press plays)
    if (doc)
      exit();
    doc = got;
    last = -1;
    bar.open(got.title ?? name, got.kind, got.T); // (first: the desk is laid out under it as the state says a recording plays)
    store.setPlayback(name);
    bus.play(true);
    feed.clear();
    hooks.enter();
    player.load(runOf(got));
    player.play(); // (a press of Play plays)
    bar.playing(player.playing());
    return true;
  }
  function exit() {
    asked += 1; // (one still being read does not open after this)
    if (!doc)
      return;
    player.pause();
    player.unload();
    doc = null;
    last = -1;
    bus.play(false);
    store.setPlayback(null);
    feed.clear();
    hooks.exit();
    bar.close();
  }
  return { bar, enter, exit, playing: () => doc?.name ?? null };
}
