// The Recorder window (Monitor group; a card: it has controls, and the dark panels' kit buttons are unreadable on their ground): record the session (rec start / rec stop: the host taps every tick, camera frame and event-log line, whatever the
// machine does, host/served/realsessionrec.py), list the recorded runs (runs list: tape + replay document + manifest, host/served/runbundle.py), play one
// back in place (the page's own playback, web/control/playback/: the 3D scene and the open Monitor panels show the recording at its time; this window only asks for it
// and marks the run that plays), delete one (to the trash, two presses). Every message is built on the host's verb rows (cmd.run); this file is the DOM only. The host tells what is recording in each frame
// (host.recording: {name, kind, t}; host.auto_record: the automatic one is on) and the catalogue in `runs` messages (host/served/routinebook.py: the runs, newest first; the automatic ones are folded at the
// end; the saved routines are the Script card's and the routines page's to list); a `recorded` message (a file written) asks for the catalogue again.
import { bindLock, unbindLock } from 'hwc/control/gate/bind.js';
import { openGate } from 'hwc/control/gate/gate.js';
import { arming, button, el, num, put, tag, textField, toggle } from 'hwc/control/ui.js';
import { inlineNote } from 'hwc/control/notice/index.js';
import { cmd } from 'hwc/control/proto/cmd.js';
import { autoGroup, runFacts, runTitle } from '../routinefacts.js';

const show = (node, on) => {
  if (node.dataset.absent === undefined)
  node.hidden = !on;
};
/** @param {any} desk the playground's desk (web/control/win/desk.js: add) @param {(m: object) => void} send the link's send
 *  @param {{ play: (name: string) => void, exit: () => void }} [playback] play a run (the page's playback), or leave it (the run it plays is gone) */
export function recorderPanel(desk, send, gate = openGate(), playback = { play: () => {}, exit: () => {} }) {
  const say = inlineNote(1);
  say.root.classList.add('line');
  const refuse = (r) => say.set(r.message, 'bad');
  const name = textField({ label: { text: 'run name', hidden: true }, placeholder: 'name' }), nameBox = el('div', { class: 'field rec-name' }, name.root);
  const start = bindLock(tag(button('Record', () => {
    if (cmd.run(send, 'rec', 'start', name.get() ? { name: name.get() } : {}, refuse))
    say.clear();
  }, { variant: 'primary' }),
    'rec.start', 'rec.start'), gate, 'rec.start');
  const end = bindLock(tag(button('End', () => {
    if (cmd.run(send, 'rec', 'end', {}, refuse))
    say.clear();
  }, { variant: 'danger' }), 'rec.end', 'rec.end'), gate, 'rec.end');
  const refresh = bindLock(tag(button('Refresh', () => {
    cmd.run(send, 'runs', 'list', {}, refuse);
  }, { size: 'sm', variant: 'quiet' }), 'runs.list', 'runs.list'), gate, 'runs.list');
  // the switch says what the host says: a press asks, and the frame after it repaints it
  function askAuto(want) {
    autoOn.set(!want);
    if (cmd.run(send, 'rec', 'auto', { on: want }, refuse))
      say.clear();
  }
  const autoOn = toggle({ label: 'Auto record', title: 'Records by itself whenever the machine moves', onChange: askAuto });
  bindLock(tag(autoOn.root, 'rec.auto', 'rec.auto'), gate, 'rec.auto');
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, ''), now = el('span', { class: 'rec-now' }, '');
  const list = el('ul', { class: 'rec-list' }), auto = autoGroup('rec-list');
  const arm = arming();
  let runs = [], playing = null; // playing: the run the page plays (playing(name): the page's playback says)
  const row = (r) => el('li', { class: 'rec-run', ...(r.name === playing ? { 'aria-current': 'true' } : {}) },
    el('div', { class: 'rec-what' }, el('strong', {}, runTitle(r)), el('div', { class: 'muted' }, runFacts(r))),
    el('div', { class: 'rec-act' },
      button(r.name === playing ? 'Playing' : 'Play', () => playback.play(r.name), { size: 'sm', variant: 'quiet' }), // (a view of data, not a command: no verb, no lock)
      bindLock(tag(button('Delete', () => { // two presses (arming): the first says what it will do, the second (within a few seconds) asks the host
        if (!arm.press(r.name)) {
          say.set('Press Delete again', 'warn');
          return;
        }
        cmd.run(send, 'runs', 'delete', { name: r.name }, refuse); // the playback lets go of it when the catalogue says it is gone (runs())
      }, { size: 'sm', variant: 'quiet' }), 'runs.delete', 'runs.delete'), gate, 'runs.delete')));
  function draw() {
    for (const b of [...list.querySelectorAll('button'), ...auto.root.querySelectorAll('button')])
      unbindLock(b); // the rows about to go: their gate subscriptions go with them (web/control/gate/bind.js)
    const asked = runs.filter((r) => !r.auto);
    list.replaceChildren(...(asked.length ? asked.map(row) : [el('li', { class: 'muted' }, 'No recordings yet')]));
    auto.show(runs.filter((r) => r.auto).map(row));
  }
  const win = desk.add({ id: 'recorder', kind: 'card', title: 'Recorder', sizes: ['m'], widths: { m: 340 }, end: [mini],
    body: [el('div', { class: 'rec-controls' }, autoOn.root, now), el('div', { class: 'rec-controls' }, nameBox, start, end, refresh), say.root, list, auto.root] });
  win.root.classList.add('rec');
  end.hidden = true;
  draw();
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible')
    refresh.click();
  }); // a run recorded or deleted while this tab was away (a bundle another page made)
  return {
    win,
    refused: (text) => say.set(text, 'bad'),
    /** a frame's host block: one recording at a time (host.recording {name, kind: session | auto | script, t} | null), and whether the automatic one is on */
    update(host) {
      const r = host.recording ?? null;
      show(start, r == null || r.kind === 'auto');
      show(end, r?.kind === 'session'); // the automatic recording gives way to a Record; a control the rig lacks stays hidden (bindLock marks it absent)
      nameBox.hidden = start.hidden;
      autoOn.set(host.auto_record === true);
      const words = r ? `${r.kind === 'auto' ? 'Auto recording' : 'Recording'} · ${num(r.t, 0)} s` : host.auto_record ? 'Waiting for motion' : 'Not recording';
      put(now, words);
      put(mini, words);
      now.dataset.on = String(r != null);
    },
    /** a `runs` message: the catalogue (a reply to this page's list, or any page's delete) */
    runs(m) {
      runs = m.runs ?? [];
      if (m.deleted)
        say.set('Moved to the trash', 'ok');
      if (playing && !runs.some((r) => r.name === playing))
        playback.exit(); // the run it plays is gone (deleted): leave it (the page tells playing(null))
      draw();
    },
    /** the run the page plays (null: none): its row says so */
    playing(n) {
      playing = n;
      draw();
    },
    /** a `recorded` message: a file was written: the catalogue again */
    recorded() {
      refresh.click();
    },
    refresh: () => refresh.click(),
    /** the line went down or moved to another machine (hubswitch.js): its catalogue, the run playing from it and an armed Delete are
     *  that machine's, not the next one's (a run of the same name there is another run): none until the next hello's list. Every down
     *  (a blip too: a hub that comes back answers the hello's list; keeping state across a move would need to know which hub each
     *  message came from) */
    forget() {
      arm.disarm();
      say.clear();
      runs = [];
      draw();
    },
  };
}
