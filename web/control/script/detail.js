// The routine chosen on the shelf: what it is, the amp a run is asked at, Run and Stop, Load into editor, Delete (two presses), and the runs it has made on
// this hub (a run belongs to the hub that ran it: each hub keeps its own run folder). Run is the page's `script` verb with name "routine"; the host
// refuses what the crank cannot do (a routine is never slowed), and a refusal is said as the host said it.
import { bindLock } from '../gate/bind.js';
import { arming, busyAnnounce, button, el, lockNode, num, numberField, put } from '../ui.js';
import { cmd } from '../proto/cmd.js';
import { endWord, inflight } from '../proto/inflight.js';

const two = (n) => String(n).padStart(2, '0');
const when = (s) => { const d = new Date(s * 1000); return `${d.getMonth() + 1}/${d.getDate()} ${two(d.getHours())}:${two(d.getMinutes())}`; };
const facts = (r) => `${num(r.duration_us / 1e6, 2)} s · ${r.n} rows × ${num(r.dt_us / 1000, 2)} ms · peak ${r.peak.map((p) => num(p, 1)).join(' ')} · id ${r.id.slice(0, 10)} · saved ${when(r.created)}`;

/** @param {{send: Function, gate: any, load: (doc: any) => void, say: any}} o @returns {{root: HTMLElement, show: (routine: any, runs: any[]) => void}} */
export function makeDetail({ send, gate, load, say }) {
  const state = { routine: null }; // the routine shown (its document: the shelf's)
  const arm = arming();
  const refuse = (r) => say.set(r.message, 'bad');
  const title = el('div', { class: 'big' }, '–'), info = el('div', { class: 'muted rinfo' }), history = el('ul', { class: 'rhist' });
  const amp = numberField({ label: 'amp', unit: '0 < amp ≤ 1: the table scaled; a dry run before the real one', min: 0.01, max: 1, step: 0.05, value: 1, snap: false });
  const runBtn = bindLock(button('Run', () => {
    if (!state.routine) return;
    say.clear();
    cmd.run(send, 'script', null, { name: 'routine', routine: state.routine.name, amp: amp.get() }, refuse);
  }, { variant: 'primary' }), gate, 'script');
  const stopBtn = bindLock(button('Stop', () => { cmd.run(send, 'stopScript', null, {}, refuse); }, { variant: 'danger' }), gate, 'stopScript'); // a stop is never locked (gate.js)
  const editBtn = button('Load into editor', () => { if (state.routine?.recipe) load(state.routine); }, { variant: 'quiet', title: 'put its parameters in the editor (the routine itself never changes: a change is a new routine)' });
  const delBtn = bindLock(button('Delete', () => {
    const r = state.routine;
    if (!r) return;
    if (!arm.press(r.name)) { say.set(`press Delete again to move ${r.name} to the routines trash`, 'warn'); return; }
    cmd.run(send, 'routines', 'delete', { name: r.name }, refuse);
  }, { variant: 'quiet' }), gate, 'routines.delete');
  const paintRun = () => (inflight.asking('script') ? busyAnnounce(runBtn, 'certifying…', 'Run') : busyAnnounce(runBtn, null, 'Run', endWord('script')));
  inflight.on((key) => { if (key === 'script') paintRun(); });
  const root = el('section', { class: 'rdetail' }, title, info, el('div', { class: 'buttons' }, amp.root, runBtn, stopBtn),
    el('div', { class: 'buttons' }, editBtn, delBtn), el('h3', {}, 'Runs on this hub'), history);

  return {
    root,
    /** show `routine` (null: none) with the runs that named its id @param {any} routine @param {any[]} runs */
    show(routine, runs) {
      if (routine?.name !== state.routine?.name) arm.disarm();
      state.routine = routine;
      root.hidden = routine === null || !!routine.error;
      if (root.hidden) return;
      put(title, routine.name);
      info.replaceChildren(el('span', {}, facts(routine)));
      lockNode(editBtn, routine.recipe ? null : 'this routine has no recipe to load');
      const mine = runs.filter((r) => r.routine?.id === routine.id);
      history.replaceChildren(...(mine.length ? mine.map((r) => el('li', {},
        el('a', { href: `/replay.html?run=${encodeURIComponent(r.name)}`, target: '_blank', rel: 'noopener' }, r.name),
        el('span', { class: 'muted' }, ` amp ${num(r.amp ?? 1, 2)} · ${num(r.duration_s ?? 0, 1)} s · ${r.ended ?? '?'}`))) : [el('li', { class: 'muted' }, 'none yet: unrun')]));
    },
  };
}
