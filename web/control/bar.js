// The control page's top bar (look/topbar.css): one system component, its
// sections in a row — the name; SIM, Pause (pause.js) and the time scale (timescale.js: log, up
// to the host's kMax, hatched past what this computer runs, sim.rtMax); MODE, the host's (Auto | Manual); TOOL, what a
// press on the 3D view does — ✥ Move pose | ✋ Disturb (pointer.js; M / D), always in sight; VIEW: Ghost, Show ▾ (what is
// drawn: inspect.js's controls in a popover), Dark; WINDOW, how far back
// every chart looks (chart/timeaxis.js); Reset layout; help. The theme is
// pinned on <html data-theme> only while it differs from the system's, and
// remembered in this browser (a convenience: it works without).
import { sliderOf, spanOf, spanText } from './chart/timeaxis.js';
import { LO, ceiling, cut, rateText, settle } from './timescale.js';
import { icon } from './disturb/gicons.js';
import { el } from './ui.js';

const KEY = 'stewart-control-theme';
const store = {
  get: () => { try { return localStorage.getItem(KEY); } catch { return null; } },
  set: (v) => { try { if (v) localStorage.setItem(KEY, v); else localStorage.removeItem(KEY); } catch { /* private */ } },
};
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const HELP = 'SIM: simulated ÷ real time (log); past what this computer runs (max, hatched) it runs flat out, behind · drag ⠿ (top right) to move a '
  + 'panel, hold Shift to snap · − / + (top left) resize it · drag the view to rotate, right-drag to pan, scroll to zoom '
  + '· click a part for its name · Keys: M Move pose tool · D Disturb tool · P pause or resume · Space resume (paused) · '
  + 'Esc cancels a press or a pending Go · Shift lifts the plate, Alt turns it (Move) · Disturb: Hit taps the plate, '
  + 'Hold pushes it, Sine shakes the table, Wind gusts the ball';

// modes: [[id, label, title, group]]; onMode(id) chosen here; onGhost(on);
// onRate(k) (a timescale asked); feed: the charts' (its window); onReset:
// the layout; show: nodes for the Show popover; pause: the Pause button (pause.js), first in SIM.
export function makeBar({ modes, onMode, onGhost, onRate, feed, onReset, show, pause }) {
  const opt = (label, title, onclick) => el('button', { class: 'opt', title, onclick }, label);
  const sec = (...c) => el('div', { class: 'sec' }, ...c);

  // ---- SIM ----
  const rate = el('input', { type: 'range', id: 'rate', min: LO, max: 2, step: 0.01, value: 0,
    'aria-label': 'time scale (log2)' });
  const rateOut = el('output', { id: 'rate-out' }, '–'), rateMax = el('span', { class: 'muted' }, '');
  let kMax = null, top = 2, asked = null; // top: the ceiling, log2; asked: what this page sent, until the frames carry it
  const show_ = (k) => {
    put(rateOut, rateText(k));
    rateOut.classList.toggle('capped', Math.log2(k) >= top - 1e-6);
  };
  rate.addEventListener('input', () => { const v = settle(+rate.value, +rate.max); rate.value = v; show_(2 ** v); });
  const ask = (v) => { asked = { k: 2 ** v, t: performance.now() }; onRate(2 ** v); };
  let held = false; // a hand on the slider: frames do not move it
  rate.addEventListener('pointerdown', () => { held = true; });
  window.addEventListener('pointerup', () => { held = false; });
  rate.addEventListener('change', () => ask(+rate.value));
  rate.addEventListener('dblclick', () => { const v = Math.min(0, +rate.max); rate.value = v; show_(2 ** v); ask(v); });
  const sim = sec(el('b', {}, 'SIM'), pause, rate, rateOut, rateMax);
  sim.classList.add('simsec');
  sim.title = 'simulated time ÷ real time (log scale). Hatched: past what this computer runs (max); asked '
    + 'there, it runs as fast as it can. Double-click: 1×';

  // ---- MODE ----
  const pills = new Map();
  const mode = sec(el('b', {}, 'MODE'));
  mode.classList.add('mode');
  let group = null;
  for (const [id, label, title, g] of modes) {
    if (g !== group) mode.append(el('span', { class: 'title' }, g)); // Auto | Manual: the machine's, then the user's
    group = g;
    const p = opt(label, `${g.toLowerCase()}: ${title}`, () => { mark(id); onMode(id); });
    pills.set(id, p);
    mode.append(p);
  }
  // why a control is off (lock), or what a press or key was refused (say): one chip, the lock's first; said
  // words go after 4 s
  const chip = el('span', { class: 'chip', role: 'status', hidden: '' });
  let why = null, said = '', sayT = 0;
  const paintChip = () => { const t = why ?? said; put(chip, t); chip.hidden = !t; };
  mode.append(chip);
  const mark = (id) => { for (const [k, p] of pills) p.classList.toggle('on', k === id); };

  // ---- TOOL ---- (the router, pointer.js, is made after the bar: tools(router) binds it)
  const tool = sec(el('b', {}, 'TOOL'));
  tool.classList.add('tool');

  // ---- VIEW ----
  let ghostOn = true;
  const ghost = opt('Ghost', 'show the target pose', () => { ghostOn = !ghostOn; ghost.classList.toggle('on', ghostOn); onGhost(ghostOn); });
  ghost.classList.add('on');
  const pop = el('div', { class: 'sys showpop', hidden: '' }, ...show);
  const showBtn = opt('Show ▾', 'what parts are drawn', () => {
    pop.hidden = !pop.hidden;
    showBtn.classList.toggle('on', !pop.hidden);
    if (!pop.hidden) { const r = showBtn.getBoundingClientRect(); pop.style.left = `${Math.max(12, r.left)}px`; pop.style.top = `${r.bottom + 10}px`; }
  });
  const close = () => { pop.hidden = true; showBtn.classList.remove('on'); };
  document.addEventListener('pointerdown', (e) => { if (!pop.hidden && !pop.contains(e.target) && e.target !== showBtn) close(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
  const doc = document.documentElement, system = window.matchMedia('(prefers-color-scheme: dark)');
  const dark = () => (doc.dataset.theme ? doc.dataset.theme === 'dark' : system.matches);
  if (store.get() && (store.get() === 'dark') !== system.matches) doc.dataset.theme = store.get();
  else store.set(null); // a pin equal to the system's look: follow the system
  const theme = opt('Dark', 'light / dark', () => {
    const want = dark() ? 'light' : 'dark';
    if ((want === 'dark') === system.matches) delete doc.dataset.theme; else doc.dataset.theme = want;
    store.set(doc.dataset.theme ?? null);
    paint();
  });
  const paint = () => theme.classList.toggle('on', dark());
  system.addEventListener('change', paint);
  paint();

  // ---- help: a popover (a touch screen has no tooltips) ----
  const helpPop = el('div', { class: 'sys showpop help', hidden: '' }, ...HELP.split(' · ').map((t) => el('p', {}, t)));
  const help = opt('?', 'how to use this page', () => {
    helpPop.hidden = !helpPop.hidden;
    help.classList.toggle('on', !helpPop.hidden);
    if (!helpPop.hidden) { const r = help.getBoundingClientRect(); helpPop.style.left = `${Math.max(12, r.right - 300)}px`; helpPop.style.top = `${r.bottom + 10}px`; }
  });
  const closeHelp = () => { helpPop.hidden = true; help.classList.remove('on'); };
  document.addEventListener('pointerdown', (e) => { if (!helpPop.hidden && !helpPop.contains(e.target) && e.target !== help) closeHelp(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeHelp(); });

  // ---- WINDOW ----
  const span = el('input', { type: 'range', id: 'span', min: 0, max: 1, step: 'any', value: sliderOf(feed.span()),
    'aria-label': 'chart window' });
  const spanOut = el('output', { id: 'span-out' }, spanText(feed.span()));
  span.addEventListener('input', () => feed.setSpan(spanOf(+span.value)));
  feed.onSpan((s) => put(spanOut, spanText(s)));
  const win = sec(el('b', {}, 'WINDOW'), span, spanOut);
  win.title = 'how far back every chart looks (1–60 s)';

  const root = el('nav', { class: 'topbar sys' },
    sec(el('h1', {}, 'Stewart 2.0')), sim, mode, tool, sec(el('b', {}, 'VIEW'), ghost, showBtn, theme), win,
    sec(Object.assign(opt('Reset layout', 'put every panel back where it started', onReset), { className: 'opt reset' }), help));
  document.body.append(root, pop, helpPop);

  /** @type {Record<string, HTMLElement> | null} */
  let toolBtn = null; // the TOOL section's buttons: { move, disturb }
  // a press or key the host or the router refused: its words, in the chip for a few seconds
  const say = (text) => {
    said = text;
    paintChip();
    clearTimeout(sayT);
    sayT = setTimeout(() => { said = ''; paintChip(); }, 4000);
  };
  return {
    root,
    // Move | Hand (the Disturb tool), lit for the router's tool; Move is dim where the plate cannot be dragged, its
    // title says why. A press here or M / D that the router refuses says why (say)
    tools(router) {
      const b = /** @type {Record<string, HTMLElement>} */ ({});
      toolBtn = b;
      for (const [t, name, label, title] of [['move', 'move', 'Move', 'Move pose: drag the plate (M)'],
        ['disturb', 'hand', 'Hand', 'Disturb: push the plate, ball, table (D)']]) {
        b[t] = opt('', title, () => { const r = router.use(t); if (!r.ok && r.reason) say(r.reason); });
        b[t].innerHTML = `${icon(name, 17)}<span class="lbl">${label}</span>`;
        tool.append(b[t]);
      }
      router.onTool((t, can) => {
        for (const k in b) b[k].classList.toggle('on', k === t);
        b.move.classList.toggle('na', !can);
        b.move.title = can ? 'Move pose: drag the plate (M)' : `Move pose: ${router.reason() ?? 'not here'}`;
      });
    },
    show: mark, // a mode chosen elsewhere (another page, the host)
    // why the controls wait (paused, power off, no link: null when none); pills and the chip say it
    lock(w) { why = w; for (const p of pills.values()) p.disabled = !!w; paintChip(); },
    say,
    ghost: () => ghostOn,
    // hello.sim: {kMax, disturb} | null (a real machine: no time scale, no Disturb)
    configure(simInfo) {
      kMax = simInfo?.kMax ?? null;
      if (toolBtn) toolBtn.disturb.hidden = !simInfo?.disturb;
      sim.hidden = !kMax;
      if (!kMax) return;
      rate.max = Math.log2(kMax);
      asked = null;
    },
    // every frame of a simulation: k the session's timescale, rtMax its ceiling (null: not measured yet)
    frame(k, rtMax) {
      if (!kMax) return;
      top = ceiling(kMax, rtMax);
      rate.style.setProperty('--cut', `${cut(top, +rate.max).toFixed(1)}%`);
      put(rateMax, rtMax == null ? '' : `max ${rateText(Math.min(kMax, rtMax))}`);
      if (asked && (Math.abs(k - asked.k) < 1e-9 || performance.now() - asked.t > 2000)) asked = null;
      if (held) return;
      const want = Math.min(+rate.max, Math.log2(asked?.k ?? k));
      if (Math.abs(+rate.value - want) > 1e-6) rate.value = want;
      show_(2 ** want);
    },
    failedRate: () => { asked = null; },
    retitle: (id, title) => { pills.get(id).title = title; }, // a mode's words once the host says them (hello)
  };
}
