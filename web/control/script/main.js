// The routines page (web/script.html): two jobs and no machine. (1) Motion generation: a generator and its parameters, compiled by the host (its motion
// space and crank-limit check) into the table a machine plays, saved by name, loaded back into the editor or deleted. (2) Data: the runs both machines recorded,
// each labelled emu or real: listed, inspected, downloaded, deleted (rundata.js). This page never drives a machine or the simulator: a saved routine is run from
// the Playground's Script card (web/control/scriptcard.js), which picks it from the same catalogue, and played back from its Recorder. So it takes no lease, has
// no Run or Stop, and reads no power state: the verbs it sends (routines compile, get, save, delete; runs list, delete) are free of both (host/contract).
// A page of the host like the Playground (host/server.py /ws), with its own small start: no 3D model and no desk, so it does not use start.js or loader.js; the
// line, the gate, the in-flight commands and the refusal path are the Playground's own modules. This file only joins them.
import { makeLink } from '../link.js';
import { unbindLock } from '../gate/bind.js';
import { createGate, openFacts } from '../gate/gate.js';
import { createPageState } from '../state/pageState.js';
import { inlineNote } from '../notice/index.js';
import { errorWords, log } from '../plain.js';
import { cmd } from '../proto/cmd.js';
import { inflight } from '../proto/inflight.js';
import { rowOf, setVerbs } from '../verbmsg.js';
import { el } from '../ui.js';
import { makeEditor } from './editor.js';
import { makePlan } from './compileloop.js';
import { makeRunData } from './rundata.js';
import { makeShelf } from './shelf.js';

const store = createPageState();
// the page's gate: the link and the verb rows are its only facts (openFacts: nothing else holds), so a control waits for the
// line and for whatever its row requires (today the rows it sends require nothing: free of the lease, a pause and a power state)
const gate = createGate(openFacts(() => ({ up: store.get().link, row: rowOf })));
const say = inlineNote(1);
say.root.classList.add('rsay');

const app = { link: null, editor: null, gens: '' }; // the line (made below) and the editor (made at the first hello that has generators)
const send = (m, o) => app.link.send(m, o);
const refuse = (r) => say.set(r.message, 'bad');

const plan = makePlan({ send, refused: refuse, changed: () => app.editor?.paint() });
const shelf = makeShelf({ send, gate, say, load: (r) => app.editor?.load(r) });
const data = makeRunData({ send, gate, say });
const lock = () => gate.changed();
function listRuns() {
  cmd.run(send, 'runs', 'list', {}, refuse);
} // the routines catalogue, told to this page (the runs are read over HTTP: rundata.js)
store.subscribe((s) => s.link, lock);

// the page's refusal path (web/control/proto/cmd.js: a command with no handler of its own): the ask it names ends, and the words are said on the page's line
// (a refusal the host sent, or one this page shaped before sending: both come here)
function refused(r) {
  const ended = inflight.refuse(r.re, r.action, r.ask, String(r.message ?? ''));
  if (ended && r.re === 'routines' && r.action === 'compile')
    plan.refusal(String(r.message ?? '')); // (only the live ask's: an older ask's late refusal must not fail the newer compile)
  say.set(String(r.message ?? ''), 'bad');
}
cmd.setRefusalSink(refused);

function onHello(m) {
  inflight.clear();
  plan.forget();
  setVerbs(m.verbs);
  store.setLink(true);
  store.setHello(m);
  const ok = rowOf('routines', 'compile') && (m.generators ?? []).length > 0;
  if (ok)
    intro.clear(); else
    intro.set('Routines aren\'t available here', 'warn');
  main.hidden = !ok;
  if (!ok)
    return;
  const key = JSON.stringify(m.generators);
  if (!app.editor || app.gens !== key) { // the first hello, or a host of another build: the forms are that host's schema
    app.gens = key;
    for (const b of app.editor?.root.querySelectorAll('button') ?? [])
      unbindLock(b); // (the old forms' gate subscriptions go with them)
    app.editor = makeEditor({ generators: m.generators, plan, send, gate, say });
    editorSlot.replaceChildren(app.editor.root);
  }
  app.editor.ask();
  listRuns(); // the routines come with the list
  data.refresh();
}

const FAILED = Object.freeze({ got: 'Couldn\'t open it', saved: 'Couldn\'t save it', deleted: 'Couldn\'t delete it' });
function fail(m) {
  log(`routines ${m.action}`, m.error);
  say.set(FAILED[m.action] ?? 'Couldn\'t do that', 'bad');
}

function onRoutines(m) {
  plan.message(m);
  if (m.action === 'saved' && m.ok) {
    say.set('Saved', 'ok');
    shelf.choose(m.data.name);
  }
  else if (m.action === 'deleted' && m.ok)
    say.set('Moved to the trash', 'ok');
  else if (m.ok === false && !['compiled', 'superseded', 'interrupted'].includes(m.action))
    fail(m);
}

function down(text) {
  plan.forget();
  data.forget();
  inflight.clear();
  store.setLink(false);
  say.set(text, 'warn');
}

app.link = makeLink({
  onOpen: () => say.clear(),
  onHello,
  onFrame: (f) => inflight.frame(f), // (the host's frames confirm the asks in flight: nothing else of them is drawn here)
  onRoutines,
  onRuns: (m) => {
    shelf.runs(m);
    if (m.deleted) {
    say.set('Moved to the trash', 'ok');
    data.refresh();
  }
  }, // a run deleted on this hub (any page): the data again
  onRecorded: () => data.refresh(), // a run's files are written: it is data now
  onRefused: refused,
  onError: (e) => {
    log('host', e.message);
    say.set(errorWords(e), e.fatal ? 'bad' : 'warn');
  },
  onDown: down,
  onWarming: (m) => intro.set('Starting'),
});
globalThis.addEventListener?.('focus', () => {
  if (store.get().link) {
  listRuns();
  data.refresh();
}
}); // (what another page or another hub saved or recorded meanwhile)

const intro = inlineNote(1); // before the first hello: the connection's words; after it: why there is nothing to plan, if so
intro.set('connecting…');
const editorSlot = el('div');
const main = el('div', { class: 'rgrid', hidden: '' },
  el('section', { class: 'card rpane' }, el('h2', {}, 'Plan'), editorSlot),
  el('section', { class: 'card rpane' }, el('h2', {}, 'Routines'), shelf.root),
  el('section', { class: 'card rpane rwide' }, el('h2', {}, 'Recorded runs'), data.root));
document.body.append(
  el('header', { class: 'topbar sys' }, el('h1', {}, 'Routines'), el('a', { class: 'rto muted', href: '/control.html' }, 'Run a routine on the Playground →')),
  el('main', { class: 'rpage' }, intro.root, main, say.root));
