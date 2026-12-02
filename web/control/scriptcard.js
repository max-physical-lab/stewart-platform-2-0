// Pose control's menu template (posecontrol.js; Position · Script): the host runs a scripted trajectory
// (host/session/scripts.py, listed by hello.scripts) — a planned move home first,
// then the trajectory streamed as written. Run / Stop are host commands;
// loop runs it again once it has ended. The readout is the panels' (dash.js).
import { button, checkbox, el, note, select, tag } from './ui.js';
import { cmd } from './proto/cmd.js';

const LOOP_REST = 0.5; // s held at the end before a loop runs again

// Small: the script and Run / Stop; medium, what it does and loop. Its mini (the card's head): its name, and whether it runs.
// send(msg): to the host (link.js).
export function scriptCard(send) {
  // state: idle | sent (Run sent, the host has not shown it yet) | running
  let scripts = {}, state = 'idle', mine = null; // mine: the script this page ran (only that one loops)
  const describe = note(), status = note();
  const pick = select('script', [], null, (n) => describe.set(scripts[n] ?? ''));
  const loop = checkbox('loop', false);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  describe.root.dataset.min = loop.root.dataset.min = 'm';
  // this page's Run or Stop, refused: the host's words on the card
  const failed = (msg) => { state = 'idle'; status.set(msg, 'bad'); };

  function run() {
    state = 'sent';
    mine = pick.get() ?? '';
    status.set('');
    cmd.run(send, 'script', null, { name: mine }, (r) => failed(r.message));
  }
  function stop() {
    cmd.run(send, 'stopScript', null, {}, (r) => failed(r.message)); // whoever started it: Stop stops the host's script
    state = 'idle';
  }

  return {
    root: el('section', { class: 'menu' }, pick.root, describe.root, loop.root,
      el('div', { class: 'cells two' }, tag(button('Run', run, { variant: 'primary' }), 'script', 'script.run'), tag(button('Stop', stop), 'stopScript', 'script.stop')), status.root),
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
      const m = s ? `${s.name} ${s.elapsed < 0 ? 'going home' : s.elapsed < s.T ? 'running' : 'done'}` : String(pick.get() ?? '');
      if (mini.textContent !== m) mini.textContent = m;
      if (state === 'sent') { if (s?.name === mine && s.elapsed < s.T) state = 'running'; return; } // another script still running is not ours starting
      if (!s) { state = 'idle'; return; }
      if (s.name !== mine) { state = 'idle'; return; } // another page's run
      if (state === 'running' && loop.get() && s.elapsed >= s.T + LOOP_REST) {
        state = 'sent';
        cmd.run(send, 'script', null, { name: s.name }, (r) => failed(r.message));
      }
    },
    failed, // this page's Run or Stop, refused
    // a mode change: nothing runs
    cancel: () => { state = 'idle'; status.set(''); },
  };
}
