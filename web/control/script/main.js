// The routines page (web/script.html): plan a routine (a generator and its parameters, compiled by the host into a table the machine plays), save it, run it
// at an amp, read the runs it made. A page of the host like the Playground (host/server.py /ws, the lease, the verb rows), with its own small start: no 3D
// model and no desk, so it does not use start.js or loader.js; the line, the gate, the lease chip, the in-flight commands and the refusal path are the
// Playground's own modules. This file only joins them: the host's messages go to compileloop.js (the compile loop), shelf.js (the catalogue) and the lease.
import { makeLink } from '../link.js';
import { makeLease } from '../lease.js';
import { unbindLock } from '../gate/bind.js';
import { createGate, gateFacts } from '../gate/gate.js';
import { stateOf, stateValue } from '../gate/powerstate.js';
import { createPageState } from '../state/pageState.js';
import { inlineNote, stateWord } from '../notice/index.js';
import { cmd } from '../proto/cmd.js';
import { inflight } from '../proto/inflight.js';
import { rowOf, setVerbs } from '../verbmsg.js';
import { el, num } from '../ui.js';
import { makeEditor } from './editor.js';
import { hubPicker } from './hubs.js';
import { makePlan } from './compileloop.js';
import { makeShelf } from './shelf.js';

const store = createPageState();
const gate = createGate(() => { const s = store.get(); return { up: s.link, paused: s.paused, off: s.power !== 'on', state: s.power, lead: s.lease, readiness: s.ready, row: rowOf }; });
const say = inlineNote(1);
say.root.classList.add('rsay');

const app = { link: null, editor: null, gens: '' }; // the line (made below) and the editor (made at the first hello that has generators)
const send = (m, o) => app.link.send(m, o);
const refuse = (r) => say.set(r.message, 'bad');

const plan = makePlan({ send, refused: refuse, changed: () => app.editor?.paint() });
const shelf = makeShelf({ send, gate, say, load: (r) => app.editor?.load(r) });
const lease = makeLease({ send, up: () => app.link.up(), refused: refuse });
const runWord = el('span', { class: 'rrun muted' });
const lock = () => gate.changed();
function listRuns() { cmd.run(send, 'runs', 'list', {}, refuse); } // the catalogue of runs and routines, told to this page
store.subscribe(gateFacts, lock);

// the page's refusal path (web/control/proto/cmd.js: a command with no handler of its own): the ask it names ends, and the words are said on the page's line
// (a refusal the host sent, or one this page shaped before sending: both come here)
function refused(r) {
  const ended = inflight.refuse(r.re, r.action, { leg: r.leg }, r.ask, String(r.message ?? ''));
  if (ended && r.re === 'routines' && r.action === 'compile') plan.refusal(String(r.message ?? '')); // (only the live ask's: an older ask's late refusal must not fail the newer compile)
  say.set(String(r.message ?? ''), 'bad');
}
cmd.setRefusalSink(refused);

function onHello(m) {
  inflight.clear();
  plan.forget();
  setVerbs(m.verbs);
  lease.hello(m);
  store.setLink(true);
  store.setPower(stateValue(m.power));
  store.setHello(m);
  const ok = rowOf('routines', 'compile') && (m.generators ?? []).length > 0;
  if (ok) intro.clear(); else intro.set('this hub has no routines (an older build, or the crank-level rig): there is nothing to plan here', 'warn');
  main.hidden = !ok;
  if (!ok) return;
  const key = JSON.stringify(m.generators);
  if (!app.editor || app.gens !== key) { // the first hello, or a host of another build: the forms are that host's schema
    app.gens = key;
    for (const b of app.editor?.root.querySelectorAll('button') ?? []) unbindLock(b); // (the old forms' gate subscriptions go with them)
    app.editor = makeEditor({ generators: m.generators, plan, send, gate, say });
    editorSlot.replaceChildren(app.editor.root);
  }
  app.editor.ask();
  listRuns(); // the routines and the runs come with the list
}

function onRoutines(m) {
  plan.message(m);
  if (m.action === 'saved' && m.ok) { say.set(`saved ${m.data.name}`, 'ok'); shelf.choose(m.data.name); }
  else if (m.action === 'deleted' && m.ok) say.set(`${m.data.name} moved to the routines trash`, 'ok');
  else if (m.ok === false && !['compiled', 'superseded', 'interrupted'].includes(m.action)) say.set(m.error ?? 'refused', 'bad');
}

function onFrame(f) {
  store.setPower(stateOf(f));
  store.setPaused(!!f.paused);
  inflight.frame(f);
  lease.frame(f);
  store.setLease(lease.view().lead);
  shelf.frame(f);
  const r = shelf.running(), c = f.host?.certifying;
  stateWord(runWord, r ? `routine ${r.elapsed <= 0 ? 'going home' : `${num(Math.min(r.elapsed, r.T), 1)} / ${num(r.T, 1)} s`}` : c ? `certifying ${c.name ?? ''}` : '');
}

function down(text) {
  lease.forget();
  plan.forget();
  inflight.clear();
  stateWord(runWord, '');
  store.setLink(false);
  store.setLease(null);
  say.set(text, 'warn');
}

app.link = makeLink({
  onOpen: () => say.clear(),
  onHello,
  onFrame,
  onRoutines,
  onRuns: (m) => shelf.runs(m),
  onRecorded: listRuns, // a run's files are written: the routine it played is `ran`
  onRefused: refused,
  onError: (e) => say.set(e.message, e.fatal ? 'bad' : 'warn'),
  onDown: down,
  onWarming: (m) => intro.set(`the host is building its session: ${m.name ?? ''}`),
});

const intro = inlineNote(1); // before the first hello: the connection's words; after it: why there is nothing to plan, if so
intro.set('connecting…');
const editorSlot = el('div');
const main = el('div', { class: 'rgrid', hidden: '' },
  el('section', { class: 'card rpane' }, el('h2', {}, 'Plan'), editorSlot),
  el('section', { class: 'card rpane' }, el('h2', {}, 'Routines'), shelf.root));
document.body.append(
  el('header', { class: 'topbar sys', 'data-kind': 'real' }, el('h1', {}, 'Routines'), hubPicker().root, lease.root, runWord),
  el('main', { class: 'rpage' }, intro.root, main, say.root));
