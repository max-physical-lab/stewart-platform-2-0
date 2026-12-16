// The Recorder window (Monitor group; a card: it has controls, and the dark panels' kit buttons are unreadable on their ground): record the session (rec start / rec stop: the host taps every tick, camera frame and event-log line, whatever the
// machine does, host/served/realsessionrec.py), list the recorded runs (runs list: tape + replay document + manifest, host/served/runbundle.py), play one
// back in place (the page's own playback, web/control/playback/: the 3D scene and the open Monitor panels show the recording at its time; this window only asks for it
// and marks the run that plays), delete one (to the trash, two presses). Every message is built on the host's verb rows (cmd.run); this file is the DOM only. The host tells what is recording in each frame
// (host.recording: {name, kind, t}) and the catalogue in `runs` messages (the runs, and the saved routines: one a run has not played yet is listed first, with
// no Play: it has no run; a run of a routine says which, host/served/routinebook.py); a `recorded` message (a file written) asks for the catalogue again.
import { bindLock, unbindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { arming, button, el, num, put, tag, textField } from '../ui.js';
import { inlineNote } from '../notice/index.js';
import { cmd } from '../proto/cmd.js';
import { playedWord, routineSub, unrunWord } from '../routinefacts.js';
import { hubTarget } from '../hubtarget.js';

const MB = 1e6;
const show = (node, on) => {
  if (node.dataset.absent === undefined)
  node.hidden = !on;
};
const size = (r) => `${num(((r.tape?.bytes ?? 0) + (r.doc?.bytes ?? 0)) / MB, 1)} MB`;
// what a run is, in one line: its kind, length, how it ended; a run recorded before the manifest says only that
const facts = (r) => (r.legacy ? `before manifests · ${size(r)}` : [r.kind ?? '?', `${num(r.duration_s ?? 0, 1)} s`, r.ended ?? '?', `${r.events ?? 0} events`, size(r), playedWord(r)].filter(Boolean).join(' · '));
// a saved routine no run has played: it has a plan and no data yet (planned and run on the routines page of this tab's machine)
const unrunRow = (r) => el('li', { class: 'rec-run' }, el('div', { class: 'rec-what' }, el('strong', {}, r.name), el('span', { class: 'muted' }, ` ${unrunWord}`), el('div', { class: 'muted' }, routineSub(r))),
  el('div', { class: 'rec-act' }, el('a', { href: `${hubTarget.origin()}/script.html`, target: '_blank', rel: 'noopener' }, 'Plan')));

/** @param {any} desk the playground's desk (web/control/win/desk.js: add) @param {(m: object) => void} send the link's send
 *  @param {{ play: (name: string) => void, exit: () => void }} [playback] play a run (the page's playback), or leave it (the run it plays is gone) */
export function recorderPanel(desk, send, gate = openGate(), playback = { play: () => {}, exit: () => {} }) {
  const say = inlineNote(1);
  say.root.classList.add('line');
  const refuse = (r) => say.set(r.message, 'bad');
  const name = textField({ label: { text: 'run name', hidden: true }, placeholder: 'name (blank: stamped)', attrs: { class: 'rec-name' } });
  const start = bindLock(tag(button('Record', () => {
    if (cmd.run(send, 'rec', 'start', name.get() ? { name: name.get() } : {}, refuse))
    say.clear();
  }, { variant: 'primary' }),
    'rec.start', 'rec.start'), gate, 'rec.start');
  const end = bindLock(tag(button('End recording', () => {
    if (cmd.run(send, 'rec', 'end', {}, refuse))
    say.clear();
  }, { variant: 'danger' }), 'rec.end', 'rec.end'), gate, 'rec.end');
  const refresh = bindLock(tag(button('Refresh', () => {
    cmd.run(send, 'runs', 'list', {}, refuse);
  }, { size: 'sm', variant: 'quiet' }), 'runs.list', 'runs.list'), gate, 'runs.list');
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, 'idle'), clock = el('span', { class: 'rec-clock muted' }, '');
  const list = el('ul', { class: 'rec-list' });
  const arm = arming();
  let runs = [], routines = [], playing = null; // playing: the run the page plays (playing(name): the page's playback says)
  function draw() {
    for (const b of list.querySelectorAll('button'))
      unbindLock(b); // the rows about to go: their gate subscriptions go with them (web/control/gate/bind.js)
    const unrun = routines.filter((r) => r.state === 'unrun' && !r.error);
    list.replaceChildren(...unrun.map(unrunRow), ...runs.map((r) => el('li', { class: 'rec-run', ...(r.name === playing ? { 'aria-current': 'true' } : {}) },
      el('div', { class: 'rec-what' }, el('strong', {}, r.label && r.label !== r.name ? r.label : r.name), el('span', { class: 'muted' }, r.label && r.label !== r.name ? ` ${r.name}` : ''),
        el('div', { class: 'muted' }, facts(r))),
      el('div', { class: 'rec-act' },
        button(r.name === playing ? 'Playing' : 'Play', () => playback.play(r.name), { size: 'sm', variant: 'quiet' }), // (a view of data, not a command: no verb, no lock)
        bindLock(tag(button('Delete', () => { // two presses (arming): the first says what it will do, the second (within a few seconds) asks the host
          if (!arm.press(r.name)) {
            say.set(`press Delete again to move ${r.name} to the trash`, 'warn');
            return;
          }
          cmd.run(send, 'runs', 'delete', { name: r.name }, refuse); // the playback lets go of it when the catalogue says it is gone (runs())
        }, { size: 'sm', variant: 'quiet' }), 'runs.delete', 'runs.delete'), gate, 'runs.delete')))));
    if (!runs.length && !unrun.length)
      list.replaceChildren(el('li', { class: 'muted' }, 'no recorded runs yet'));
  }
  const win = desk.add({ id: 'recorder', kind: 'card', title: 'Recorder', sizes: ['m'], widths: { m: 340 }, end: [mini],
    body: [el('div', { class: 'rec-controls' }, name.root, start, end, refresh, clock), say.root, list] });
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
    /** a frame's host block: host.recording {name, kind: session | auto | script, t} | null */
    update(host) {
      const r = host.recording ?? null;
      show(start, r == null || r.kind === 'auto');
      show(end, r?.kind === 'session'); // the automatic recording (the drives on) gives way to a Record; a control the rig lacks stays hidden (bindLock marks it absent)
      put(clock, r ? `${r.kind} ${r.name} · ${num(r.t, 1)} s` : '');
      put(mini, r ? `● ${num(r.t, 0)} s` : 'idle');
    },
    /** a `runs` message: the catalogue (a reply to this page's list, or any page's delete) */
    runs(m) {
      runs = m.runs ?? [];
      routines = m.routines ?? [];
      if (m.deleted)
        say.set(`${m.deleted} moved to the trash`, 'ok');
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
      routines = [];
      draw();
    },
  };
}
