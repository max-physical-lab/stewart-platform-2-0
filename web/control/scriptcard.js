// Pose control's menu template (posecontrol.js; Position · Script): the host runs a saved routine (planned and saved on /script.html, which
// only plans: the runs catalogue lists them) — a planned move home first, then its table played as saved, at the amp the operator asks (a dry-run
// multiplier). Run / Stop are host commands; loop runs it again once it has ended. The readout is the panels' (the dash module).
import { policy } from './policy.js';
import { busyAnnounce, button, checkbox, el, num, numberField, select, tag } from './ui.js';
import { routineSub } from './routinefacts.js';
import { bindReason, inlineNote, stateWord } from './notice/index.js';
import { cmd } from './proto/cmd.js';
import { endWord, inflight } from './proto/inflight.js';
import { certifyingOf, planningLabel } from './proto/certifying.js';
import { bindLock } from './gate/bind.js';
import { openGate } from './gate/gate.js';

const LOOP_REST = policy.script.loopRestS; // s held at the end before a loop runs again

// Small: the routine, its amp and Run / Stop; medium, what it is and loop. Its mini (the card's head): whether it runs.
// send(msg): to the host (link.js).
export function scriptCard(send, gate = openGate(), reason) {
  if (typeof reason !== 'function') throw new TypeError('scriptCard: reason is the window reason-slot lane (notice/index.js reasonSlot().lane(rank, { visible }))');
  // mine: the run this page asked and has not stopped, `{routine, amp}` (only that one loops); Run's wait is the store's (inflight 'script')
  let held = [], mine = null;
  const describe = inlineNote(), status = inlineNote();
  bindReason({ set: reason }, gate, ['script']); // Run's gate reason: the window's reason slot (a refusal of the loop is status's)
  const sayRoutine = (n) => { const r = held.find((x) => x.name === n); describe.set(r ? routineSub(r) : 'nothing saved: plan one on the Routines page'); };
  const pick = select('routine', [], null, sayRoutine);
  const amp = numberField({ label: 'amp', unit: '0 < amp ≤ 1: the saved table scaled (a dry run before the real one)', min: 0.01, max: 1, step: 0.05, value: 1, snap: false });
  const plan = el('a', { class: 'muted', href: '/script.html', target: '_blank', rel: 'noopener' }, 'Plan routines →'); // (plans, compiles and saves: the page runs nothing)
  const loop = checkbox('loop', false);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  describe.root.dataset.min = loop.root.dataset.min = plan.dataset.min = 'm';
  // this page's Run or Stop, refused: the host's words on the card
  const failed = (msg) => { mine = null; status.set(msg, 'bad'); };
  // Run's busy label: the host's certifying (its percent, or the stage it names) while the Run asks; none when it does not
  let cert = null;
  // a certification belongs to the Run that asked: a Run that starts asking (sent) clears the last one's; a press the store holds back
  // (a Run already waiting) starts nothing, so the certification it shows stays
  let asked = false;
  const runBtn = tag(button('Run', () => run(), { variant: 'primary' }), 'script', 'script.run');
  const paintRun = () => (inflight.asking('script') ? busyAnnounce(runBtn, planningLabel(cert), 'Run') : busyAnnounce(runBtn, null, 'Run', endWord('script')));
  inflight.on((key) => {
    if (key !== 'script') return;
    const now = inflight.asking('script');
    if (now && !asked) cert = null; // a Run started asking: the press (same frame), before any frame certifies it
    asked = now;
    paintRun(); // the frame that shows it, a refusal, a lapse
  });

  // one Run: the saved routine named, at an amp (the host loads it, certifies it and records it: host/served/routinerun.py)
  function ask(routine, a) {
    mine = { routine, amp: a };
    cmd.run(send, 'script', null, { name: 'routine', routine, amp: a }, (r) => failed(r.message));
  }
  function run() {
    status.set('');
    const routine = pick.get();
    if (!routine) { status.set('no routine saved: plan one on the Routines page', 'bad'); return; }
    ask(routine, amp.get());
  }
  function stop() {
    mine = null; // nothing loops after a Stop, whoever started the script
    cmd.run(send, 'stopScript', null, {}, (r) => failed(r.message)); // whoever started it: Stop stops the host's script
  }

  const stopBtn = bindLock(tag(button('Stop', stop), 'stopScript', 'script.stop'), gate, 'stopScript'); // a stop is never locked (DV8)
  // an unanswered Stop is said in the Power window's cue area (stopcue.js): a mode switch hides this card, not the cue
  bindLock(runBtn, gate, 'script'); // Run waits for the power, the pause and another page's lease (gate/gate.js)
  return {
    root: el('section', { class: 'menu' }, pick.root, describe.root, amp.root, loop.root,
      el('div', { class: 'cells two' }, runBtn, stopBtn), plan, status.root),
    mini,
    // the saved routines (a `runs` message's `routines`: host/served/routinebook.py), the one picked kept while it is still there
    routines(list) {
      held = (list ?? []).filter((r) => !r.error);
      const was = pick.get();
      pick.options(held.map((r) => [r.name, r.name]), held.some((r) => r.name === was) ? was : held[0]?.name ?? null);
      sayRoutine(pick.get());
    },
    // every frame: loop a finished script; a script stopped elsewhere is not ours to loop
    frame(f) {
      const s = f.host.script;
      // going home: the host's elapsed is 0 until the way home ends (scriptrun.py elapsed = progress.prog, advanced after the home)
      const m = s ? `${mine?.routine ?? s.name} ${s.elapsed <= 0 ? 'going home' : s.elapsed < s.T ? 'running' : 'done'}` : String(pick.get() ?? '');
      stateWord(mini, m);
      if (inflight.asking('script')) { cert = certifyingOf(f, ['script', 'record']); paintRun(); return; } // Run sent, the host has not shown it yet (the frame that shows it confirmed it first)
      if (!s) { mine = null; return; } // not running (a run another page asked is not in `mine`: only this page's loops)
      if (mine && loop.get() && inflight.get('script')?.state === 'shown' && s.elapsed >= s.T + LOOP_REST) {
        const why = gate.why('script'); // the loop waits for what Run waits for (the power, the pause, another page's lease): it stops here, said
        if (why) { mine = null; status.set(why, 'bad'); return; }
        ask(mine.routine, mine.amp);
      }
    },
    failed, // this page's Run or Stop, refused
    // a host went away or a new session said hello: the Run this page started is the old session's, and its refusal is stale (#241)
    forget: () => { mine = null; status.set(''); },
    // a mode change: nothing runs
    cancel: () => { mine = null; inflight.drop('script'); status.set(''); },
  };
}
