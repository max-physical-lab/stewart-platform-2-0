// The control page's console (look/console.css): one fixed card at the top right, the same size and place whatever
// happens — no control appears, moves or reflows when a lock, a refusal or a load comes; each has its own room. Its rows,
// top to bottom, in the order a person reads a machine before touching it:
//   head      which machine (machinepill.js: SIM blue | REAL red badge, name, its clock or its link)
//   DRIVER    who drives (lease.js), Take control / Arm agents
//   LINK      the real machine's device and counters (not on a sim)
//   E-stop    every drive brakes and holds (never locked); End loads (a sim's: lit while a load acts)
//   MODE      the host's modes, Manual | Auto, one segmented control
//   TIME      a sim's: Pause (pause.js), the time scale (timescale.js: log, to hello.sim.kMax, hatched past what this computer runs)
//   WORLD     a sim's: the tool of a press on the view (✥ Move | ✋ Hand, pointer.js; M / D) and its Pitcher and Disturb windows
//   status    why the controls wait (lock), else what a press was refused (say, 4 s), else ready: one line, always there
//   foot      Components (a phone's: library.js; a desktop's is at the top left), Ghost, View ▾ (viewmenu.js), ⌘K (palette.js)
// A phone (body.phone, win/phone.js): across the top, head + E-stop and MODE, its ⋯ opens the rest under them.
import { LO, ceiling, cut, rateText, settle } from './timescale.js';
import { icon } from './disturb/gicons.js';
import { el, tag } from './ui.js';
import { viewMenu } from './viewmenu.js';

const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const READY = 'ready';

// modes: [[id, label, title, group]] (modebar.js modeList); onMode(id); onGhost(on); onRate(k); onStop() (E-stop: sent
// always); onEndLoads(); feed: the charts' (its window); onReset: the layout; show: Show's nodes; pause: Pause (pause.js);
// machine: machinePill(); lease: its root (lease.js); tabs: the phone's Components button; palette: the ⌘K button; away: the
// library's handle (library.js away / isAway), for the WORLD row's window toggles.
export function makeConsole({ modes, onMode, onGhost, onRate, onStop, onEndLoads = () => {}, feed, onReset, show, pause,
  machine = null, lease = null, tabs = null, palette = null, away = null }) {
  const opt = (label, title, onclick) => el('button', { class: 'opt', title, onclick }, label);
  const row = (cls, label, ...c) => el('div', { class: `row ${cls}` }, label == null ? null : el('b', {}, label), ...c);

  // ---- E-stop | End loads ----
  const estop = el('button', { class: 'opt danger estop-b', title: 'brake and hold: every drive brakes to rest (F7) and holds',
    onclick: () => onStop() }, 'E-stop');
  const endLoads = el('button', { class: 'opt danger endloads', 'data-off': '', title: 'end every load and take the weight off',
    onclick: () => onEndLoads() }, 'End loads');
  const stop = row('stop', null, estop, endLoads);

  // ---- MODE: Manual | Auto, a group each (a pill's title: its mode's, or the lock's reason while locked) ----
  const pills = new Map(), own = new Map(), groups = new Map();
  const segs = el('div', { class: 'segs' });
  tag(segs, 'mode', 'bar.modes');
  for (const [id, label, title, g] of modes) {
    if (!groups.has(g)) {
      const seg = el('div', { class: 'seg' }), grp = el('div', { class: 'grp' }, el('span', { class: 'cap' }, g), seg);
      groups.set(g, { seg, grp });
      segs.append(grp);
    }
    const t = `${g.toLowerCase()}: ${title}`, { seg, grp } = groups.get(g);
    own.set(id, t);
    const p = opt(label, t, () => { mark(id); onMode(id); });
    pills.set(id, p);
    seg.append(p);
    grp.style.flexGrow = String(seg.children.length); // each group as wide as its pills
  }
  const mark = (id) => { for (const [k, p] of pills) p.classList.toggle('on', k === id); };
  const modeRow = row('modes', 'MODE', segs);

  // ---- TIME (a sim's) ----
  const rate = el('input', { type: 'range', id: 'rate', 'data-verb': 'sim.timescale', 'data-widget': 'bar.rate', min: LO, max: 2, step: 0.01,
    value: 0, 'aria-label': 'time scale (log2)' });
  const rateOut = el('output', { id: 'rate-out' }, '–'), rateMax = el('span', { class: 'muted' }, '');
  let kMax = null, top = 2, asked = null, held = false; // top: the ceiling, log2; asked: sent, until the frames carry it; held: a hand on it
  const show_ = (k) => { put(rateOut, rateText(k)); rateOut.classList.toggle('capped', Math.log2(k) >= top - 1e-6); };
  rate.addEventListener('input', () => { const v = settle(+rate.value, +rate.max); rate.value = v; show_(2 ** v); });
  const ask = (v) => { asked = { k: 2 ** v, t: performance.now() }; onRate(2 ** v); };
  rate.addEventListener('pointerdown', () => { held = true; });
  window.addEventListener('pointerup', () => { held = false; });
  rate.addEventListener('change', () => ask(+rate.value));
  rate.addEventListener('dblclick', () => { const v = Math.min(0, +rate.max); rate.value = v; show_(2 ** v); ask(v); });
  const time = row('time', 'TIME', pause, rate, rateOut, rateMax);
  time.title = 'simulated time ÷ real time (log). Hatched: past what this computer runs (max); asked there, it runs as fast as it can. Double-click: 1×';

  // ---- WORLD (a sim's): the tool, and the world's windows ----
  const toolBox = el('div', { class: 'seg tools' });
  const winBtn = (id, label, title) => {
    const b = opt(label, title, () => away?.away(id, !away.isAway(id)));
    const paint = () => b.classList.toggle('on', !away?.isAway(id)); // on the desk (the Components menu and its × move it too)
    b.classList.add('wtoggle');
    paint();
    away?.onChange?.(paint);
    return b;
  };
  const world = row('world', 'WORLD', toolBox,
    el('div', { class: 'wins' }, winBtn('pitcher', 'Pitcher', 'the Pitcher window: throw, drop, place the ball'),
      winBtn('disturb', 'Disturb', 'the Disturb window: hits, pushes, shakes, wind')));

  // ---- status: the lock's reason, else what was refused (4 s), else ready ----
  const status = el('div', { class: 'row status', role: 'status' }, READY);
  let why = null, said = '', sayT = 0;
  const paintStatus = () => {
    const t = why ?? (said || READY);
    put(status, t);
    status.title = t;
    status.dataset.tone = why ? 'lock' : said ? 'said' : 'ready';
  };

  // ---- foot: (a phone's Components), Ghost, View ▾, ⌘K ----
  let ghostOn = true;
  const ghost = opt('Ghost', 'show the target pose (translucent)', () => { ghostOn = !ghostOn; ghost.classList.toggle('on', ghostOn); onGhost(ghostOn); });
  ghost.classList.add('on');
  const view = viewMenu({ show, feed, onReset });
  const foot = row('foot', null, tabs, el('span', { class: 'gap' }), ghost, view.button, palette);

  const root = el('nav', { class: 'console sys', 'data-kind': 'sim', 'aria-label': 'machine console' },
    machine?.head, row('driver', null, lease), machine?.link, stop, modeRow, time, world, status, foot);
  document.body.append(root, view.pop);
  // where what hangs from the top of the page starts (--bar-bottom: the paused badge, the rebuilt prompt): under the
  // console when it runs across the top (a phone), else the page's own top
  const bottom = () => {
    const r = root.getBoundingClientRect();
    document.documentElement.style.setProperty('--bar-bottom', `${r.left < window.innerWidth / 3 ? r.bottom : 0}px`);
  };
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(bottom).observe(root);

  /** @type {Record<string, HTMLElement> | null} */
  let toolBtn = null;
  const say = (text) => {
    said = text;
    paintStatus();
    clearTimeout(sayT);
    sayT = setTimeout(() => { said = ''; paintStatus(); }, 4000);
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
        b[t].innerHTML = `${icon(name, 15)}<span class="lbl">${label}</span>`;
        toolBox.append(b[t]);
      }
      router.onTool((t, can) => {
        for (const k in b) b[k].classList.toggle('on', k === t);
        b.move.classList.toggle('na', !can);
        b.move.title = can ? 'Move pose: drag the plate (M)' : `Move pose: ${router.reason() ?? 'not here'}`;
      });
    },
    show: mark, // a mode chosen elsewhere (another page, the host)
    loads(on) { if (on) endLoads.removeAttribute('data-off'); else endLoads.setAttribute('data-off', ''); },
    // why the controls wait (null: none): the pills' titles and the status line; modeWhy(id): why that mode may not run
    lock(w, modeWhy = (_id) => null) {
      why = w;
      for (const [id, p] of pills) { const m = w ?? modeWhy(id); p.disabled = !!m; p.title = m ?? own.get(id); }
      paintStatus();
    },
    say,
    ghost: () => ghostOn,
    // hello.sim: {kMax, disturb} | null (a real machine: no time, no world); kind: hello.kind (sim | emu | real)
    configure(simInfo, kind = simInfo ? 'sim' : 'real') {
      root.dataset.kind = simInfo ? 'sim' : kind;
      kMax = simInfo?.kMax ?? null;
      time.hidden = world.hidden = !simInfo;
      endLoads.hidden = !simInfo?.disturb;
      if (machine?.link) machine.link.hidden = !!simInfo;
      if (toolBtn) toolBtn.disturb.hidden = !simInfo?.disturb;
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
    retitle: (id, title) => { own.set(id, title); pills.get(id).title = why ?? title; }, // a mode's words once the host says them
  };
}
