// A generator's parameter form, built from its schema (hello.generators: host/routines/generators/__init__.py catalogue). One builder per parameter kind
// (the schema's closed set: num, int, enum, vec6, table); a generator that uses only those needs no page code. The schema carries the bounds, the
// units and the words; the host validates again (the page's bounds are a hint, not the rule). values() is the `params` object a compile takes.
// A field edit calls onChange(); a table's row buttons too. set(values) puts values in without calling it (a loaded routine's recipe).
import { button, el, lockNode, numberField, select } from '../ui.js';

const AXES = ['x', 'y', 'z', 'roll', 'pitch', 'yaw'];

// one number box of a schema entry (a parameter, a table column, one axis of a vec6)
function numBox(p, label, hidden, onChange, value = p.default) {
  return numberField({ label: hidden ? { text: label, hidden: true } : label, unit: p.unit ?? '', min: p.lo, max: p.hi, step: p.kind === 'int' ? 1 : undefined, value,
    snap: p.kind === 'int', overflow: true, onChange });
}

function enumBox(p, label, hidden, onChange, value = p.default) {
  return select(hidden ? { text: label, hidden: true } : label, p.choices.map((c) => [c, c]), value, onChange);
}

// a control for one scalar entry: {root, get, set}
function scalar(p, label, hidden, onChange, value) {
  const c = p.kind === 'enum' ? enumBox(p, label, hidden, onChange, value) : numBox(p, label, hidden, onChange, value);
  return { root: c.root, get: () => c.get(), set: (v) => c.set(v) };
}

function vec6(p, onChange) {
  const boxes = AXES.map((a, i) => numBox({ ...p, kind: 'num', unit: i < 3 ? 'mm' : '°' }, a, false, onChange, p.default[i]));
  return { root: el('div', { class: 'vec6' }, ...boxes.map((b) => b.root)), get: () => boxes.map((b) => b.get()),
    set: (v) => boxes.forEach((b, i) => b.set(Array.isArray(v) ? v[i] : v)) };
}

function table(p, onChange) {
  const body = el('tbody');
  const rows = []; // {tr, cells: {key: control}}
  const addRow = (values = null) => {
    const cells = new Map(); // column key -> its control
    const tr = el('tr', {}, ...p.columns.map((c) => {
      const ctl = scalar(c, c.key, true, onChange, values ? values[c.key] : c.default);
      cells.set(c.key, ctl);
      return el('td', {}, ctl.root);
    }), el('td', {}, button('×', () => {
      if (rows.length > p.min_rows) {
      rows.splice(rows.findIndex((r) => r.tr === tr), 1);
      tr.remove();
      count();
      onChange();
    }
    },
      { size: 'sm', variant: 'quiet', title: 'remove this row', attrs: { 'aria-label': 'remove this row' } })));
    rows.push({ tr, cells });
    body.append(tr);
    count();
  };
  const add = button('+ row', () => {
    addRow(rows.length ? Object.fromEntries([...rows.at(-1).cells].map(([k, c]) => [k, c.get()])) : null);
    onChange();
  },
    { size: 'sm', variant: 'quiet', title: `a row like the last (at most ${p.max_rows})` });
  const count = () => lockNode(add, rows.length >= p.max_rows ? `at most ${p.max_rows} rows` : null);
  const head = el('thead', {}, el('tr', {}, ...p.columns.map((c) => el('th', {}, c.unit ? `${c.key} (${c.unit})` : c.key)), el('th')));
  const set = (list) => {
    body.replaceChildren();
    rows.length = 0;
    (list.length ? list : p.default).forEach((v) => addRow(v));
  };
  set(p.default);
  return { root: el('div', { class: 'ptable' }, el('table', { class: 'ui-table' }, head, body), add),
    get: () => rows.map((r) => Object.fromEntries([...r.cells].map(([k, c]) => [k, c.get()]))), set };
}

/**
 * The form of one generator: {root, values(), set(values)}. `gen` is its entry of hello.generators ({name, doc, params}).
 * @param {any} gen @param {() => void} onChange
 */
export function makeForm(gen, onChange) {
  const parts = gen.params.map((p) => {
    const c = p.kind === 'table' ? table(p, onChange) : p.kind === 'vec6' ? vec6(p, onChange) : scalar(p, p.key, false, onChange, p.default);
    const wide = p.kind === 'table' || p.kind === 'vec6';
    const root = wide ? el('div', { class: 'pwide' }, el('div', { class: 'ptitle' }, p.unit ? `${p.key} (${p.unit})` : p.key, el('span', { class: 'muted' }, ` ${p.doc}`)), c.root) : c.root;
    return { key: p.key, c, root };
  });
  return {
    root: el('div', { class: 'pform' }, ...parts.map((x) => x.root)),
    values: () => Object.fromEntries(parts.map((x) => [x.key, x.c.get()])),
    /** @param {Record<string, any>} v the parameters of a recipe (a key it lacks keeps its value) */
    set(v) {
      for (const x of parts)
      if (v[x.key] !== undefined)
      x.c.set(v[x.key]);
    },
  };
}
