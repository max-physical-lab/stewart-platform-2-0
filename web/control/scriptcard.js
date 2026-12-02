// Pose control's menu template (posecontrol.js; Position · Script): the host runs a scripted trajectory
// (host/session/scripts.py, listed by hello.scripts) — a planned move home first,
// then the trajectory streamed as written. Run / Stop are host commands;
// loop runs it again once it has ended. The readout is the panels' (dash.js).
import { busyAnnounce, button, checkbox, el, select, tag } from './ui.js';
import { bindReason, inlineNote, notice, reasonSlot, stateWord } from './notice/index.js';
import { cmd } from './proto/cmd.js';
import { endWord, inflight, STOP_UNANSWERED } from './proto/inflight.js';
import { certifyingOf, planningLabel } from './proto/certifying.js';
import { bindLock } from './gate/bind.js';
import { openGate } from './gate/gate.js';

const LOOP_REST = 0.5; // s held at the end before a loop runs again

// Small: the script and Run / Stop; medium, what it does and loop. Its mini (the card's head): its name, and whether it runs.
// send(msg): to the host (link.js).
export function scriptCard(send, gate = openGate(), reason = reasonSlot().lane(2) /* the Target window's slot's lane (notice/index.js) */) {
  // mine: the script this page ran and has not stopped (only that one loops); Run's wait is the store's (inflight 'script')
  let scripts = {}, mine = null;
  const describe = inlineNote(), status = inlineNote();
  bindReason({ set: reason }, gate, ['script']); // Run's gate reason: the window's reason slot (a refusal of the loop is status's)
  const stopCue = notice({ level: 'assertive', className: 'note warn' }); // the Stop unanswered: an assertive notice, held until a shown answer (status stays polite)
  const pick = select('script', [], null, (n) => describe.set(scripts[n] ?? ''));
  const loop = checkbox('loop', false);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  describe.root.dataset.min = loop.root.dataset.min = 'm';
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

  function run() {
    mine = pick.get() ?? '';
    status.set('');
    cmd.run(send, 'script', null, { name: mine }, (r) => failed(r.message));
  }
  function stop() {
    mine = null; // nothing loops after a Stop, whoever started the script
    cmd.run(send, 'stopScript', null, {}, (r) => failed(r.message)); // whoever started it: Stop stops the host's script
  }

  const stopBtn = bindLock(tag(button('Stop', stop), 'stopScript', 'script.stop'), gate, 'stopScript'); // a stop is never locked (DV8)
  // a Stop unanswered past the ask wait: said in its own assertive node (no busy label); a frame that shows the script gone ends the timeout (inflight)
  // and clears it only then (shown): a new press or a refusal does NOT clear it (the stop is still unconfirmed)
  inflight.on((key, c) => { if (key !== 'stopScript') return; if (c?.state === 'timeout') stopCue.show(STOP_UNANSWERED, { sticky: true }); else if (c?.state === 'shown') stopCue.clear(); });
  bindLock(runBtn, gate, 'script'); // Run waits for the power, the pause and another page's lease (gate/gate.js)
  return {
    root: el('section', { class: 'menu' }, pick.root, describe.root, loop.root,
      el('div', { class: 'cells two' }, runBtn, stopBtn), stopCue.root, status.root),
    mini,
    // hello.scripts: name -> label
    configure(list) {
      scripts = list;
      pick.options(Object.keys(list).map((n) => [n, n]), list.sway ? 'sway' : Object.keys(list)[0]);
      describe.set(list[pick.get()] ?? '');
    },
    // every frame: loop a finished script; a script stopped elsewhere is not ours to loop
    frame(f) {
      const s = f.host.script;
      // going home: the host's elapsed is 0 until the way home ends (scriptrun.py elapsed = progress.prog, advanced after the home)
      const m = s ? `${s.name} ${s.elapsed <= 0 ? 'going home' : s.elapsed < s.T ? 'running' : 'done'}` : String(pick.get() ?? '');
      stateWord(mini, m);
      if (inflight.asking('script')) { cert = certifyingOf(f, ['script', 'record']); paintRun(); return; } // Run sent, the host has not shown it yet (the frame that shows it confirmed it first)
      if (!s || s.name !== mine) { mine = null; return; } // not running, or another page's run
      if (mine && loop.get() && inflight.get('script')?.state === 'shown' && s.elapsed >= s.T + LOOP_REST) {
        const why = gate.why('script'); // the loop waits for what Run waits for (the power, the pause, another page's lease): it stops here, said
        if (why) { mine = null; status.set(why, 'bad'); return; }
        cmd.run(send, 'script', null, { name: s.name }, (r) => failed(r.message));
      }
    },
    failed, // this page's Run or Stop, refused
    // a mode change: nothing runs
    cancel: () => { mine = null; inflight.drop('script'); status.set(''); },
  };
}
