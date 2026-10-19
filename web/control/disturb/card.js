// The Disturb window (a card on the desk, every mode): the world's hand on
// the machine (host/disturb.py) — taps, pushes, step loads, a weight,
// sines, chirps, wind, twists, the table shaking. A preset chosen, its size
// and timing set here; where and which way by the slingshot on the plate
// (sling.js: Aim) or the preset's own. Apply sends it; Stop all ends every
// load. Below: the responses the host measured (host/response.py), and the
// load applied against the platform's deviation over time (the charts'
// feed: samples' dF, dM, dDev). Small: the presets and Apply; medium: the
// fields and the responses; large: and the charts.
import { timeChart } from '../chart/timechart.js';
import { num } from '../readout.js';
import { button, el, note, select, slider } from '../ui.js';
import { DEFAULTS, FIELDS, SHAPES, command, mark, resized, sizeRange, verdict } from './model.js';
import { copyText } from './gmodel.js';

const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const vec = (v, d = 0) => (v ? v.map((x) => x.toFixed(d)).join(', ') : '–');

// send(msg): to the host (link.js); onKind(name, preset, edits) as the choice changes; onAim(on): the slingshot armed
export function disturbCard(desk, send, { onKind = (..._a) => {}, onAim = (..._a) => {}, onHands = (..._a) => {} } = {}) {
  const status = note();
  let kinds = {}, kind = null, edits = {}, aiming = false, sizer = null; // sizer: the size slider
  const chips = el('span', { class: 'seg dist-kinds' });
  const sizeBox = el('div', {}), fieldsBox = el('div', { 'data-min': 'm' });
  const where = el('div', { class: 'muted line', 'data-min': 'm' }, '');
  const aim = el('button', { class: 'btn', 'aria-pressed': 'false', title: 'press on the plate, pull back, release: a slingshot' },
    'Aim');
  aim.addEventListener('click', () => setAim(!aiming));
  const apply = button('Apply', () => fire(), true);
  const stop = Object.assign(button('Stop all', () => { status.set(''); send({ type: 'sim', action: 'undisturb' }); }),
    { title: 'end every load and take the weight off' });
  const list = el('ol', { class: 'dist-events', 'data-min': 'm' });
  // the hands: two gestures on the plate (gesture.js), what a click and a drag do, the last one in the shared words
  let saidCb = null, handSays = false, hands = true, last = null; // hands: on; last: the newest event's cmd (copy as command)
  const handsBtn = el('button', { class: 'btn', 'aria-pressed': 'true', title: 'click: hit · drag: push — on the plate; off: the plate is for picking parts' }, '✋ Hands on');
  handsBtn.addEventListener('click', () => {
    hands = !hands;
    handsBtn.setAttribute('aria-pressed', String(hands));
    handsBtn.classList.toggle('on', hands);
    handsBtn.textContent = hands ? '✋ Hands on' : '✋ Hands off';
    onHands(hands);
  });
  handsBtn.classList.add('on');
  const weightIcon = el('span', { class: 'ic gest-weight' }, '⚖');
  const legend = el('div', { class: 'gest-legend' }, ...['✋', '〰', '↻', '💨', '▦'].map((i) => el('span', { class: 'ic' }, i)), weightIcon);
  const saidText = el('span', { class: 'said-text' }, 'nothing applied yet');
  const copy = el('button', { class: 'btn', title: 'copy the last load as a command (for scripts and agents)', disabled: '' }, 'copy as command');
  copy.addEventListener('click', () => { if (last) navigator.clipboard?.writeText(copyText(last)); });
  const said = el('div', { class: 'gest-said' }, saidText, copy);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const chart = (unit, series) => { const c = el('canvas'); timeChart(c, feed, { unit, range: { floor: 0.5 }, ticks: (lo, hi) => [0, hi], series });
    return el('div', { class: 'chart', style: 'height: 64px' }, c); };
  let feed = null; // set below (the charts read it)

  function setAim(on) {
    aiming = on && (kinds[kind]?.on === 'force' || kind === 'weight'); // a couple, the table: no point to aim
    aim.disabled = !(kinds[kind]?.on === 'force' || kind === 'weight');
    aim.setAttribute('aria-pressed', String(aiming));
    aim.classList.toggle('on', aiming);
    onAim(aiming);
  }
  function choose(name) {
    kind = name;
    edits = {};
    for (const b of chips.children) b.classList.toggle('on', b.dataset.k === name);
    render();
  }
  // the size, the time shape ('as': any of them on this preset's target) and its fields
  function render() {
    const k = { ...kinds[kind], ...edits }, r = sizeRange(k);
    const s = sizer = slider({ label: r.label, unit: r.unit, min: r.min, max: r.max, step: r.step,
      value: Math.min(r.max, k[r.key]), onInput: (x) => { edits[r.key] = x; changed(); } });
    s.root.querySelector('label').textContent = `${r.label} (${r.unit})`;
    if (k[r.key] > r.max) edits[r.key] = r.max;
    const as = k.shape && select('as', Object.keys(SHAPES).map((x) => [x, SHAPES[x]]), k.shape, (x) => {
      const keep = { at: edits.at, dir: edits.dir };
      edits = { shape: x, ...Object.fromEntries(Object.entries(keep).filter(([, v]) => v !== undefined)) };
      for (const [key] of FIELDS[x] ?? []) edits[key] ??= kinds[kind][key] ?? DEFAULTS[key];
      const size = resized(kinds[kind], { ...kinds[kind], ...edits });
      if (size !== undefined) edits.size = size; // another unit: a tenth of its top
      render();
    });
    sizeBox.replaceChildren(s.root);
    fieldsBox.replaceChildren(...(as ? [as.root] : []), ...(FIELDS[k.shape] ?? []).map(([key, label, unit, min, max, step]) =>
      slider({ label, unit, min, max, step, value: k[key], onInput: (x) => { edits[key] = x; changed(); } }).root));
    setAim(aiming);
    changed();
  }
  function changed() {
    const k = { ...kinds[kind], ...edits }, at = k.at, dir = k.dir;
    put(where, k.on === 'torque' ? `about ${k.axis}` : k.on === 'base' ? `the table, along ${vec(dir, 2)}`
      : `at ${vec(at)} mm${dir ? `, along ${vec(dir, 2)}` : ''}`);
    onKind(kind, k, edits);
  }
  function fire() {
    if (!kind) return;
    status.set('');
    send(command(kind, kinds[kind], edits));
  }

  const w = desk.add({ id: 'disturb', kind: 'card', title: 'Disturb', sizes: ['s', 'm', 'l'], widths: { s: 250, m: 300, l: 330 },
    end: [mini],
    body: [el('div', { class: 'cells two' }, handsBtn, stop), legend, said,
      el('details', { class: 'dist-adv', 'data-min': 'm' }, el('summary', {}, 'Advanced ▸ recipes (battery, scripts)'), chips, sizeBox,
        fieldsBox, where, el('div', { class: 'cells two' }, aim, apply)), status.root, list,
      el('div', { 'data-min': 'l', class: 'dist-charts' })] });

  return {
    win: w,
    weightIcon,
    // the prototype UIs (gui*.js): what the copy and stop buttons do, and the newest recipe's words as they change
    copyLast: () => { if (last) navigator.clipboard?.writeText(copyText(last)); },
    stopAll: () => { status.set(''); send({ type: 'sim', action: 'undisturb' }); },
    onSaid: (f) => { saidCb = f; },
    // the hand's own words while a gesture is down (gesture.js): shown in place of the last event's; null: the events' again
    liveSay: (t) => { handSays = !!t; if (t) put(saidText, t); },
    // hello.sim.disturb: {kinds, limits, massMax}; null: a real machine (nothing to disturb with)
    configure(d, theFeed) {
      kinds = d?.kinds ?? {};
      if (theFeed && !feed) {
        feed = theFeed;
        w.root.querySelector('.dist-charts').append(
          chart('N', [{ get: (b) => b.dF, color: '--red', label: (b) => num(b.dF, 2) },
            { get: (b) => b.dM, color: '--pose-yaw', label: (b) => num(b.dM, 3) }]),
          chart('mm', [{ get: (b) => b.dDev, color: '--sky', label: (b) => num(b.dDev, 3) }]));
      }
      chips.replaceChildren(...Object.entries(kinds).map(([n, k]) =>
        el('button', { 'data-k': n, title: k.label, onclick: () => choose(n) }, n[0].toUpperCase() + n.slice(1))));
      w.show(!!d);
      if (d) choose(kinds[kind] ? kind : Object.keys(kinds)[0]);
    },
    // the slingshot's aim: at [x, y] mm on the plate, dir, size (the slider's units) | a weight's spot
    aimed(a, now = true) {
      if (!kind) return;
      const key = sizeRange({ ...kinds[kind], ...edits }).key;
      Object.assign(edits, { at: a.at.map((x) => Math.round(x)) }, a.dir ? { dir: a.dir.map((x) => +x.toFixed(3)) } : {},
        a.size !== undefined && key === 'size' ? { size: a.size } : {});
      if (edits.size !== undefined && key === 'size') sizer?.set(edits.size);
      changed();
      if (now) fire();
    },
    kind() {
      if (!kind) return null;
      const k = { ...kinds[kind], ...edits }, r = sizeRange(k);
      return { name: kind, ...k, top: r.max, unit: r.unit };
    },
    frame(d) { // the frame's sim.disturb
      if (!d) return;
      const newest = d.events[d.events.length - 1];
      if (newest?.cmd && newest.say) {
        last = newest.cmd;
        if (!handSays) put(saidText, `≈ ${newest.say}${newest.live ? ' · acting' : ''}`);
        copy.disabled = false;
      }
      const live = d.events.filter((e) => e.live).length;
      saidCb?.(newest?.say ? `≈ ${newest.say}` : '', live > 0);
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
    aiming: () => aiming,
    hands: () => hands,
    failed: (msg) => status.set(msg, 'bad'),
  };
}
