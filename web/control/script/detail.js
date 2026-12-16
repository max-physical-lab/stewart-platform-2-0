// The routine chosen on the shelf: what it is, Load into editor, Delete (two presses). This page plans, compiles, saves and deletes routines; it does not run
// anything: a routine is run from the Playground's Script card (web/control/scriptcard.js), which picks it from the same catalogue (one folder for both hubs).
// The runs a routine made are data, managed in the Recorded runs card (rundata.js), where each is labelled with its machine.
import { bindLock } from '../gate/bind.js';
import { arming, button, el, lockNode, num, put } from '../ui.js';
import { cmd } from '../proto/cmd.js';
import { conditionsWord } from '../routinefacts.js';

const two = (n) => String(n).padStart(2, '0');
const when = (s) => {
  const d = new Date(s * 1000);
  return `${d.getMonth() + 1}/${d.getDate()} ${two(d.getHours())}:${two(d.getMinutes())}`;
};
const facts = (r) => `${num(r.duration_us / 1e6, 2)} s · ${r.n} rows × ${num(r.dt_us / 1000, 2)} ms · peak ${r.peak.map((p) => num(p, 1)).join(' ')} · id ${r.id.slice(0, 10)} · saved ${when(r.created)}`;

/** @param {{send: Function, gate: any, load: (doc: any) => void, say: any}} o @returns {{root: HTMLElement, show: (routine: any) => void}} */
export function makeDetail({ send, gate, load, say }) {
  const state = { routine: null }; // the routine shown (its document: the shelf's)
  const arm = arming();
  const refuse = (r) => say.set(r.message, 'bad');
  const title = el('div', { class: 'big' }, '–'), info = el('div', { class: 'muted rinfo' });
  const editBtn = button('Load into editor', () => {
    if (state.routine?.recipe)
    load(state.routine);
  }, { variant: 'quiet', title: 'put its parameters in the editor (the routine itself never changes: a change is a new routine)' });
  const delBtn = bindLock(button('Delete', () => {
    const r = state.routine;
    if (!r)
      return;
    if (!arm.press(r.name)) {
      say.set(`press Delete again to move ${r.name} to the routines trash`, 'warn');
      return;
    }
    cmd.run(send, 'routines', 'delete', { name: r.name }, refuse);
  }, { variant: 'quiet' }), gate, 'routines.delete');
  const root = el('section', { class: 'rdetail' }, title, info, el('div', { class: 'buttons' }, editBtn, delBtn));

  return {
    root,
    /** show `routine` (null: none) @param {any} routine */
    show(routine) {
      if (routine?.name !== state.routine?.name)
        arm.disarm();
      state.routine = routine;
      root.hidden = routine === null || !!routine.error;
      if (root.hidden)
        return;
      put(title, routine.name);
      info.replaceChildren(el('div', {}, facts(routine)), el('div', {}, `compiled for ${conditionsWord(routine)}`));
      lockNode(editBtn, routine.recipe ? null : 'this routine has no recipe to load');
    },
  };
}
