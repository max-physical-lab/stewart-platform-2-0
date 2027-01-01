// The editor: choose a generator, set its parameters (the form is the generator's own schema, form.js), read what the host compiled (a plot of the six
// axes, the check about this hub's home, the verdict), and save it under a name. Nothing here runs the machine: a routine runs from the shelf, after
// it is saved. The compiled routine is the host's (a compile is asked again at each pause: compileloop.js); the page keeps no copy of its table.
import { bindLock, relock } from 'hwc/control/gate/bind.js';
import { button, el, put, select, store, textField } from 'hwc/control/ui.js';
import { cmd } from 'hwc/control/proto/cmd.js';
import { makeForm } from './form.js';
import { makeReadout } from './readout.js';

const NAME = /^[A-Za-z0-9_.-]{1,40}$/; // the host's rule (core/paths.py RECORD_NAME, ≤ 40: host/routines/store.py check_name); the host checks again

// what is on the form, kept by the browser: a page that loads itself again (web/shared/fresh.js, a deploy) gives it back
const DRAFT = 'sp2.routine.draft';

/** @param {{generators: any[], plan: any, send: Function, gate: any, say: any}} o */
export function makeEditor({ generators, plan, send, gate, say }) {
  const gens = new Map(generators.map((g) => /** @type {[string, any]} */ ([g.name, g])));
  const changed = () => {
    const g = String(pick.get()), values = forms.get(g).values();
    store.set(DRAFT, { gen: g, values, name: name.get() });
    plan.edit(g, values);
  };
  const forms = new Map(generators.map((g) => /** @type {[string, any]} */ ([g.name, makeForm(g, () => changed())])));
  const pick = select('generator', generators.map((g) => [g.name, g.name]), generators[0]?.name ?? null, (name) => {
    show(name);
    changed();
  });
  const doc = el('div', { class: 'muted' });
  const host = el('div', { class: 'forms' }, ...[...forms.values()].map((f) => f.root));
  const readout = makeReadout();
  const name = textField({ label: { text: 'name', hidden: true }, placeholder: 'name to save as', attrs: { class: 'rname', maxlength: '40' }, onInput: () => {
    store.set(DRAFT, { ...store.get(DRAFT), name: name.get() });
    paint();
  } });
  const why = () => (!plan.state.shown ? 'compile a routine first (it is saved exactly as it was compiled)' : NAME.test(name.get()) ? null : 'name: letters, digits, _ . - (at most 40)');
  const save = bindLock(button('Save', () => {
    const shown = plan.state.shown;
    if (!shown)
      return;
    cmd.run(send, 'routines', 'save', { name: name.get(), compiled: shown.data.id }, (r) => say.set(r.message, 'bad'));
  }, { variant: 'primary' }), gate, 'routines.save', () => why());

  function show(g) {
    for (const [n, f] of forms)
      f.root.hidden = n !== g;
    put(doc, gens.get(g)?.doc ?? '');
  }

  function paint() {
    readout.paint(plan.state);
    relock(save);
  }

  const root = el('section', { class: 'editor' }, el('div', { class: 'ehead' }, pick.root, doc), host, readout.root,
    el('div', { class: 'buttons' }, name.root, save));
  const kept = store.get(DRAFT);
  if (kept && forms.has(kept.gen)) {
    try {
      forms.get(kept.gen).set(kept.values ?? {});
      pick.set(kept.gen);
      name.set(kept.name ?? '');
    } catch (e) { // another build's form took other values: this one starts at its defaults
      console.warn('the kept form does not fit', e);
      forms.get(kept.gen).set(Object.fromEntries(gens.get(kept.gen).params.map((p) => [p.key, p.default])));
    }
  }
  show(pick.get());
  return {
    root,
    paint,
    /** compile the form as it is (the first time, and when a hello brings a new session) */
    ask: changed,
    /** a saved routine's recipe in the form: its generator and parameters (the routine itself is not changed: this compiles a new one). @param {any} r */
    load(r) {
      const { gen, params } = r.recipe;
      if (!forms.has(gen)) {
        say.set('This motion isn\'t available here', 'bad');
        return;
      }
      pick.set(gen);
      show(gen);
      forms.get(gen).set(params);
      name.set(`${r.name}-2`.slice(0, 40));
      changed();
    },
  };
}
