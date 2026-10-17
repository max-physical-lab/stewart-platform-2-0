// Script card (Script mode): the host runs a scripted trajectory
// (host/scripts.py, listed by hello.scripts) — a planned move home first,
// then the trajectory streamed as written. Run / Stop are host commands;
// loop runs it again once it has ended. The readout is the panels' (dash.js).
import { button, buttons, card, checkbox, note, select } from './ui.js';

const LOOP_REST = 0.5; // s held at the end before a loop runs again

// send(msg): to the host (link.js).
export function scriptCard(send) {
  // state: idle | sent (Run sent, the host has not shown it yet) | running
  let scripts = {}, state = 'idle', mine = null; // mine: the script this page ran (only that one loops)
  const describe = note(), status = note();
  const pick = select('script', [], '', (n) => describe.set(scripts[n] ?? ''));
  const loop = checkbox('loop', false);

  function run() {
    state = 'sent';
    mine = pick.get();
    status.set('');
    send({ type: 'script', name: mine });
  }
  function stop() {
    send({ type: 'stopScript' }); // whoever started it: Stop stops the host's script
    state = 'idle';
  }

  return {
    root: card('Script', pick.root, describe.root, loop.root,
      buttons(button('Run', run, true), button('Stop', stop)), status.root),
    // hello.scripts: name -> label
    configure(list) {
      scripts = list;
      pick.options(Object.keys(list).map((n) => [n, n]), list.sway ? 'sway' : Object.keys(list)[0]);
      describe.set(list[pick.get()] ?? '');
    },
    // every frame: loop a finished script; a script stopped elsewhere is not ours to loop
    frame(f) {
      const s = f.host.script;
      if (state === 'sent') { if (s && s.elapsed < s.T) state = 'running'; return; }
      if (!s) { state = 'idle'; return; }
      if (s.name !== mine) { state = 'idle'; return; } // another page's run
      if (state === 'running' && loop.get() && s.elapsed >= s.T + LOOP_REST) {
        state = 'sent';
        send({ type: 'script', name: s.name });
      }
    },
    // a refused Run of this page's (errors go to every page: the others ignore it)
    failed: (msg) => { if (state === 'sent') { state = 'idle'; status.set(msg, 'bad'); } },
    // a mode change: nothing runs
    cancel: () => { state = 'idle'; status.set(''); },
  };
}
