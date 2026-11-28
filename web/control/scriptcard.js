// Script card (Script mode): the host runs a scripted trajectory
// (host/scripts.py, listed by hello.scripts) — a planned move home first,
// then the trajectory streamed as written. Run / Stop are host commands;
// loop runs it again once it has ended. The readout is the panels' (dash.js).
import { button, checkbox, el, note, select, tag } from './ui.js';

const LOOP_REST = 0.5; // s held at the end before a loop runs again

// A window of the desk (a card): small, the script and Run / Stop; medium,
// what it does and loop. Collapsed: its name, and whether it runs.
// send(msg): to the host (link.js).
export function scriptCard(desk, send) {
  // state: idle | sent (Run sent, the host has not shown it yet) | running
  let scripts = {}, state = 'idle', mine = null; // mine: the script this page ran (only that one loops)
  const describe = note(), status = note();
  const pick = select('script', [], '', (n) => describe.set(scripts[n] ?? ''));
  const loop = checkbox('loop', false);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  describe.root.dataset.min = loop.root.dataset.min = 'm';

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
    win: desk.add({ id: 'script', kind: 'card', title: 'Script', sizes: ['s', 'm'], widths: { s: 240, m: 268 },
      end: [mini], body: [pick.root, describe.root, loop.root,
        el('div', { class: 'cells two' }, tag(button('Run', run, true), 'script', 'script.run'), tag(button('Stop', stop), 'stopScript', 'script.stop')), status.root] }),
    // hello.scripts: name -> label
    configure(list) {
      scripts = list;
      pick.options(Object.keys(list).map((n) => [n, n]), list.sway ? 'sway' : Object.keys(list)[0]);
      describe.set(list[pick.get()] ?? '');
    },
    // every frame: loop a finished script; a script stopped elsewhere is not ours to loop
    frame(f) {
      const s = f.host.script;
      const m = s ? `${s.name} ${s.elapsed < 0 ? 'going home' : s.elapsed < s.T ? 'running' : 'done'}` : pick.get();
      if (mini.textContent !== m) mini.textContent = m;
      if (state === 'sent') { if (s?.name === mine && s.elapsed < s.T) state = 'running'; return; } // another script still running is not ours starting
      if (!s) { state = 'idle'; return; }
      if (s.name !== mine) { state = 'idle'; return; } // another page's run
      if (state === 'running' && loop.get() && s.elapsed >= s.T + LOOP_REST) {
        state = 'sent';
        send({ type: 'script', name: s.name });
      }
    },
    failed: (msg) => { state = 'idle'; status.set(msg, 'bad'); }, // this page's Run or Stop, refused
    // a mode change: nothing runs
    cancel: () => { state = 'idle'; status.set(''); },
  };
}
