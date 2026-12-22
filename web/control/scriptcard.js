// Pose control's menu template (posecontrol.js; Position · Script): the host runs a saved routine (planned, compiled and saved on /script.html, which
// only plans: the runs catalogue lists them). A saved routine is a compiled executable, immutable: it is run as it is, with no parameter (a
// different amplitude is a different routine); the host takes the plate home first. A routine last judged under another setup is judged again first. Run / Stop are host commands. How this page's run ended is said here, with Watch (the page's playback), once its recording is written
// (`recorded`: the host's word on how it ended); loop runs it again then, if it finished. The readout is the panels' (the dash module).
import { busyAnnounce, button, checkbox, el, select, tag } from './ui.js';
import { endedWord, routineSub } from './routinefacts.js';
import { bindReason, inlineNote, stateWord } from './notice/index.js';
import { cmd } from './proto/cmd.js';
import { endWord, inflight } from './proto/inflight.js';
import { bindLock } from './gate/bind.js';
import { openGate } from './gate/gate.js';

// Small: the routine and Run / Stop; medium, what it is and loop. Its mini (the card's head): whether it runs.
// send(msg): to the host (link.js); watch(name): play a recording (page.js: the playback).
export function scriptCard(send, gate = openGate(), reason, watch = (_name) => {}) {
  if (typeof reason !== 'function')
    throw new TypeError('scriptCard: reason is the window reason-slot lane (notice/index.js reasonSlot().lane(rank, { visible }))');
  // mine: the run this page asked, `{routine, record, again}`: the recording it makes (the frames name it) and whether a loop may follow (not after a
  // Stop); kept until its recording is written. Run's wait is the store's (inflight 'script')
  let held = [], mine = null, seen = null; // seen: the recording Watch plays
  const describe = inlineNote(), status = inlineNote();
  bindReason({ set: reason }, gate, ['script']); // Run's gate reason: the window's reason slot (a refusal of the loop is status's)
  const sayRoutine = (n) => {
    const r = held.find((x) => x.name === n);
    describe.set(r ? routineSub(r) : 'No routines yet');
  };
  const pick = select('routine', [], null, sayRoutine);
  const plan = el('a', { class: 'muted', href: '/script.html', target: '_blank', rel: 'noopener' }, 'Plan routines →'); // (plans, compiles and saves: the page runs nothing)
  const loop = checkbox('loop', false);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  describe.root.dataset.min = loop.root.dataset.min = plan.dataset.min = 'm';
  const watchBtn = button('Watch', () => watch(seen), { size: 'sm', variant: 'quiet' }); // (a view of data: no verb, no lock)
  const result = (name) => {
    seen = name;
    watchBtn.hidden = name === null;
  };
  result(null);
  const over = (msg, tone) => {
    mine = null;
    status.set(msg, tone);
  };
  // this page's Run, refused; one its own Stop cancelled while the host still judged it was stopped, as asked. (The host's refusal of a Stop is its cue's)
  const failed = (msg) => {
    if (mine?.again === false)
      over('Stopped', 'warn');
    else
      over(msg, 'bad');
  };
  // Run's busy label: only while the press waits for the host's word (seconds when the way home is planned first)
  const runBtn = tag(button('Run', () => run(), { variant: 'primary' }), 'script', 'script.run');
  const paintRun = () => (inflight.asking('script') ? busyAnnounce(runBtn, 'Starting…', 'Run') : busyAnnounce(runBtn, null, 'Run', endWord('script')));
  inflight.on((key) => {
    if (key === 'script')
    paintRun();
  }); // the frame that shows it, a refusal, a lapse

  // one Run: the saved routine named, nothing else (the host loads it, checks it against this machine and records it: host/served/routinerun.py)
  function ask(routine) {
    mine = { routine, record: null, again: true };
    result(null);
    status.set(''); // (the last run's word: a loop's next pass is not "Finished")
    cmd.run(send, 'script', null, { name: 'routine', routine }, (r) => failed(r.message));
  }
  function run() {
    const routine = pick.get();
    if (!routine) {
      status.set('No routines yet', 'bad');
      return;
    }
    ask(routine);
  }
  function stop() {
    if (mine)
      mine.again = false; // nothing loops after a Stop, whoever started the script
    cmd.run(send, 'stopScript', null, {}, (r) => over(r.message, 'bad')); // whoever started it: Stop stops the host's script
  }

  const stopBtn = bindLock(tag(button('Stop', stop), 'stopScript', 'script.stop'), gate, 'stopScript'); // a stop is never locked (DV8)
  // an unanswered Stop is said on the Machine window's cue line (stopcue.js): a mode switch hides this card, not the cue
  bindLock(runBtn, gate, 'script'); // Run waits for the power, the pause and another page's lease (gate/gate.js)
  return {
    root: el('section', { class: 'menu' }, pick.root, describe.root, loop.root,
      el('div', { class: 'cells two' }, runBtn, stopBtn), el('div', { class: 'cells pick' }, status.root, watchBtn), plan),
    mini,
    // the saved routines (a `runs` message's `routines`: host/served/routinebook.py), the one picked kept while it is still there
    routines(list) {
      held = (list ?? []).filter((r) => !r.error);
      const was = pick.get();
      pick.options(held.map((r) => [r.name, r.name]), held.some((r) => r.name === was) ? was : held[0]?.name ?? null);
      sayRoutine(pick.get());
    },
    // every frame: what runs, and the recording this page's run makes
    frame(f) {
      const s = f.host.script;
      const m = s ? `${mine?.routine ?? s.name} ${s.elapsed < s.T ? 'running' : 'done'}` : String(pick.get() ?? '');
      stateWord(mini, m);
      if (inflight.asking('script')) {
        paintRun();
        return;
      } // Run sent, the host has not shown it yet (the frame that shows it confirmed it first)
      if (!mine || mine.record !== null)
        return; // (a run another page asked is not in `mine`)
      if (s && f.host.recording?.kind === 'script')
        mine.record = f.host.recording.name;
      else if (!s) { // over with no recording of its own (a session recording holds it): there is no word on how it ended, so nothing follows it
        if (mine.again && loop.get())
          status.set('Not repeated: a recording is on', 'warn');
        mine = null;
      }
    },
    /** a `recorded` message: the recording of this page's run is written: how it ended, Watch, and the next pass of a loop @param {{name: string, ended?: string}} m */
    recorded(m) {
      if (!mine || mine.record !== m.name)
        return;
      const { routine, again } = mine;
      mine = null;
      result(m.name);
      status.set(endedWord(m.ended) ?? 'Stopped', m.ended === 'done' ? 'ok' : 'warn');
      if (!again || !loop.get() || m.ended !== 'done')
        return;
      const why = gate.why('script'); // the loop waits for what Run waits for (the power, the pause, another page's lease): it stops here, said
      if (why)
        status.set(why, 'bad');
      else
        ask(routine);
    },
    failed, // this page's Run, refused
    // a host went away or a new session said hello: the Run this page started is the old session's, and its refusal is stale (#241). A run whose
    // recording is known is still told when it is written (its name is its own); a loop does not go on over a lost line
    forget: () => {
      if (mine?.record == null)
        mine = null;
      else
        mine.again = false;
      result(null);
      status.set('');
    },
    // a mode change: nothing follows the run (how it ended is still told when its recording is written)
    cancel: () => {
      if (mine)
        mine.again = false;
      inflight.drop('script');
      status.set('');
    },
  };
}
