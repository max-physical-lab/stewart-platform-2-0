// The Disturb card on the desk: the cap (a percentage of the host's top, for the hands and for Apply), Apply (the kind's
// preset as the card edits it, sent as one command), the advanced fields (the preset's time shape, where, copy as command)
// and what the host measured of each load. Below: the charts. End loads is the console's (console.js), not the card's.
// The kind (Hit | Hold | Sine | Wind) and the cap are the view's (view.js): the card shows them and reports the cap.
// The window's width is the dock's (guia.js).
import { setVar } from '../style.js';
import { bindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { timeChart } from '../chart/timechart.js';
import { num } from 'hwc/ui/format.js';
import { button, el, lockNode, put, slider, tag } from '../ui.js';
import { inlineNote, stateWord } from '../notice/index.js';
import { copyText } from './gmodel.js';
import { FIELDS, command, mark, sized, sizeRange, verdict } from './model.js';
import { dockPx } from './guia.js';
import { cmd } from '../proto/cmd.js';
import { makeCard } from '../window/card.js';
const vec = (v, d = 0) => (v ? v.map((x) => num(x, d)).join(', ') : '–');

// desk: the desk; send(msg): to the host (web/control/link.js); onSet({pct}): the cap as the card moves it; onSay(text, tone): a result
// (Copy's word), shown on the line under the view: the card's body folds away in the dock, where Copy is too
export function disturbCard(desk, send, { onSet = (..._a) => {}, onSay = (..._a) => {}, gate = openGate() } = {}) {
  const status = inlineNote();
  let kinds = {}, limits = {}, massMax = 1, name = null, edits = {}, pct = 100, last = null;
  const capSlider = slider({ label: 'Cap', unit: '%', min: 0, max: 100, step: 1, value: pct,
    onInput: (x) => { pct = x; edits = { ...edits, size: undefined }; onSet({ pct }); render(); } });
  const capNote = el('span', { class: 'muted' }, '');
  const sizeBox = el('div', {}, capSlider.root, capNote);
  const fieldsBox = el('div', { 'data-min': 'm' });
  const where = el('div', { class: 'muted line', 'data-min': 'm' }, '');
  const apply = bindLock(tag(button('Apply', () => fire(), { variant: 'primary' }), 'sim.disturb', 'disturb.add'), gate, 'sim.disturb');
  const endAll = () => { status.set(''); cmd.run(send, 'sim', 'undisturb', {}, (r) => status.set(r.message, 'bad')); };
  const list = el('ol', { class: 'dist-events', 'data-min': 'm' });
  const saidText = el('span', { class: 'said-text note' }, 'nothing applied yet');
  const copy = button('copy as command', () => copyLast(), { title: 'copy the last load as a command (for scripts and agents)' });
  lockNode(copy, 'nothing applied yet'); // unlocked by the first load the host reports (frame)
  const said = el('div', { class: 'gest-said' }, saidText, copy);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const chart = (unit, series) => { const c = el('canvas'); timeChart(c, feed, { unit, range: { floor: 0.5 }, ticks: (lo, hi) => [0, hi], series });
    return setVar(el('div', { class: 'chart' }, c), '--chart-h', '64px'); };
  let feed = null; // set by configure (the charts read it)
  let presets = {}; // the dock's kind → its preset: hello.sim.disturb.dock.presets (host/world/recipes.py DOCK)

  // the preset as the card edits it, and its range (the host's limit for the shape and target)
  const preset = () => (name ? { ...kinds[name], ...edits } : null);
  const range = () => (name ? sizeRange(preset(), limits, massMax) : null);
  // the size the cap sends: its share of the range's top (a mass its own)
  function sizeNow() {
    const r = range();
    if (!r) return null;
    edits = { ...edits, [r.key]: sized(r, pct) };
    return r;
  }
  function render() {
    const k = preset(), r = sizeNow();
    capSlider.set(pct);
    if (!k || !r) { fieldsBox.replaceChildren(); stateWord(capNote, ''); stateWord(where, ''); return; }
    put(capNote, `${r.label} ${edits[r.key]} ${r.unit} at ${pct} %`);
    fieldsBox.replaceChildren(...(FIELDS[k.shape] ?? []).map(([key, label, unit, min, max, step]) =>
      slider({ label, unit, min, max, step, value: k[key], onInput: (x) => { edits = { ...edits, [key]: x }; changed(); } }).root));
    changed();
  }
  function changed() {
    const k = preset() ?? {}, at = k.at, dir = k.dir;
    put(where, k.on === 'torque' ? `about ${k.axis}` : k.on === 'base' ? `the table, along ${vec(dir, 2)}`
      : `at ${vec(at)} mm${dir ? `, along ${vec(dir, 2)}` : ''}`);
  }
  function fire() {
    if (!name) return;
    status.set('');
    sizeNow();
    try { if (send(command(name, kinds[name], edits)) === false) status.set(cmd.NOT_CONNECTED, 'bad'); } catch (e) { status.set(String(e?.message ?? e), 'bad'); } // a value the row refuses: the card's status
  }
  function copyLast() {
    if (!last) return onSay('Nothing to copy yet', '');
    if (!navigator.clipboard?.writeText) return onSay('Copy failed: no clipboard here', 'bad');
    let text;
    try { text = copyText(last); } catch (e) { return status.set(String(e?.message ?? e), 'bad'); }
    navigator.clipboard.writeText(text).then(
      () => onSay('Copied the last load as a command', 'ok'),
      (err) => onSay(`Copy failed: ${err?.message ?? 'refused'}`, 'bad'));
  }

  // one size: the dock's width is the open state's (dockPx), set again whenever the desk sets the size
  let dock = null; // the window's element, once the desk has made it
  const { win: w, failed } = makeCard(desk, { status, id: 'disturb', title: 'Disturb', sizes: ['m'], widths: { m: 300 },
    sized: () => { if (dock) setVar(dock, '--win-w', dockPx(dock)); },
    head: [], end: [mini], // End loads is the console's (Phase 6: one control of sim.undisturb)
    body: [said, sizeBox, el('div', { class: 'cells two' }, apply, copy),
      el('details', { class: 'dist-adv', 'data-min': 'm' }, el('summary', {}, 'Advanced ▸ fields, where'), fieldsBox, where),
      status.root, list, el('div', { 'data-min': 'l', class: 'dist-charts' })] });
  dock = w.root;
  setVar(dock, '--win-w', dockPx(dock));

  return {
    win: w,
    copyLast, stopAll: endAll, hasLast: () => !!last,
    // hello.sim.disturb: {kinds, limits, massMax, dock}; null: a real machine (nothing to disturb with)
    configure(d, theFeed) {
      status.set(''); // a status from before this hello (a refusal, a thrown ValueError) is stale: it clears on every connect (#241)
      kinds = d?.kinds ?? {};
      presets = d?.dock?.presets ?? {};
      limits = d?.limits ?? {};
      massMax = d?.massMax ?? 1;
      if (theFeed && !feed) {
        feed = theFeed;
        w.root.querySelector('.dist-charts').append(
          chart('N', [{ get: (b) => b.dF, color: '--red', label: (b) => num(b.dF, 2) },
            { get: (b) => b.dM, color: '--pose-yaw', label: (b) => num(b.dM, 3) }]),
          chart('mm', [{ get: (b) => b.dDev, color: '--sky', label: (b) => num(b.dDev, 3) }]));
      }
      w.show(!!d);
      render();
    },
    // the view's kind (Hit | Hold | Sine | Wind, as its preset) and cap: shown and sent by the card
    show(kind, cap) {
      const next = presets[kind] ?? null;
      if (next !== name) edits = {};
      name = next;
      pct = cap;
      render();
    },
    // the cap moved elsewhere (the hands' or the card's own, echoed): the slider and the size follow without a rebuild
    cap(p) { if (p !== pct) { pct = p; render(); } },
    // the frame's sim.disturb
    frame(d) {
      if (!d) return;
      const newest = d.events[d.events.length - 1];
      if (newest?.cmd && newest.say) {
        last = newest.cmd;
        stateWord(saidText, `≈ ${newest.say}${newest.live ? ' · acting' : ''}`); // the said line: a readout (form 3)
        lockNode(copy, null);
      }
      const live = d.events.filter((e) => e.live).length;
      put(mini, live ? `${live} acting` : d.weight ? `${d.weight.mass} kg on` : '');
      const shown = d.events.slice(-4).reverse();
      while (list.children.length > shown.length) list.lastChild.remove();
      shown.forEach((e, i) => {
        const li = list.children[i] ?? list.appendChild(el('li', {}, el('b'), el('span'), el('div', { class: 'muted' })));
        put(li.children[0], mark(e.metrics));
        put(li.children[1], ` ${e.label} ${e.mass ?? num(e.size, 3)} ${e.mass !== undefined ? 'kg' : e.unit}${e.live ? ' · acting' : ''}`);
        put(li.children[2], verdict(e.metrics));
        li.className = !e.metrics.done ? 'open' : e.metrics.survived ? 'ok' : 'bad';
      });
    },
    status, // the window's one status line (web/control/window/defineWindow.js)
    failed,
  };
}
