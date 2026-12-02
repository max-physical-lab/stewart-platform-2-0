// Size: 169 lines, over the 150 target (Phase 9 checked, kept whole): makeConsole is one card whose rows read the same state (acting, logMax,
// top, kMax, held, why, said, toolSeg); each row's lock and words are closures over it.
// The control page's console (look/console.css): one fixed card at the top right, the same size and place whatever
// happens — no control appears, moves or reflows when a lock, a refusal or a load comes; each has its own room. Its rows,
// top to bottom, in the order a person reads a machine before touching it:
//   head      which machine (machinepill.js: SIM blue | REAL red badge, name, its clock or its link)
//   DRIVER    who drives (lease.js), Take control
//   LINK      the real machine's device and counters (not on a sim)
//   TIME      a sim's: Pause (pause.js), the time scale (timescale.js: log, to hello.sim.kMax, hatched past what this computer runs)
//   TOOL      a sim's: the tool of a press on the view (✥ Drag | ✋ Disturb, pointer.js; M / D), and End loads at its end (the hands'
//             loads: lit while one acts). E-stop is the Power card's (pinned: power.js); the modes are Pose control's (modeswitch.js)
//   foot      the status (why the controls wait, else what a press was refused (say, 4 s), else ready: always there, the row's
//             room), then Components (a phone's: library.js), Ghost, View ▾ (viewmenu.js), ⌘K (palette.js)
// (user 11-30: End loads and the status had a row each — two flat strips of equal weight; they share the rows they belong to)
// A phone (body.phone, win/phone.js): across the top, the head, its ⋯ opens the rest under it.
import { setVar } from './style.js';
import { bindLock, relock } from './gate/bind.js';
import { isAbsent, openGate } from './gate/gate.js';
import { LO, ceiling, cut, rateText, settle } from './timescale.js';
import { icon } from './disturb/gicons.js';
import { slider } from 'hwc/ui/index.js';
import { button, el, lockNode, num, put, seg, tag, toggle } from './ui.js';
import { viewMenu } from './viewmenu.js';
import { inflight } from './proto/inflight.js';
import { notice } from './notice/index.js';
import { policy } from './policy.js';

const READY = 'ready';
const NO_LOAD = 'no load is acting: nothing to end';

// onGhost(on); onRate(k); onEndLoads(); feed: the charts' (its window); onReset: the layout; show: Show's nodes; pause: Pause
// (pause.js); machine: machinePill(); lease: its root (lease.js); tabs: the phone's Components button; palette: the ⌘K button.
export function makeConsole({ onGhost, onRate, onEndLoads = () => {}, feed, onReset, show, pause,
  machine = null, lease = null, tabs = null, palette = null, gate = openGate() }) {
  const row = (cls, label, ...c) => el('div', { class: `row ${cls}` }, label == null ? null : el('b', {}, label), ...c);

  // ---- End loads (a sim's): the one control of sim.undisturb (the Disturb card has none). The gate's reason first (the link);
  // then the page's own: no load acts, nothing to end (loads(on) asks again)
  let acting = false;
  const endLoads = tag(button('End loads', () => onEndLoads(), { shape: 'pill', variant: 'danger', title: 'end every load and take the weight off',
    attrs: { class: 'endloads' } }), 'sim.undisturb', 'disturb.off');
  bindLock(endLoads, gate, 'sim.undisturb', () => (acting ? null : NO_LOAD));

  // ---- TIME (a sim's) ----
  // the range is the kit's slider (readout none: rateOut shows the text, the hatch and the capped class are this file's); the value takes
  // settle() on each drag (the kit's limit: the user's values only), so the box and the host see the settled value
  // the track's top, log2 of hello.sim.kMax (configure): declared before the slider whose limit reads it
  let logMax = 2;
  const sl = slider({ label: { text: 'time scale (log2)', hidden: true }, min: LO, max: 2, step: 0.01, value: 0, readout: 'none',
    valuetext: (x) => rateText(2 ** x), attrs: { id: 'rate' }, limit: (x) => settle(x, logMax),
    onInput: (x) => show_(2 ** x), onChange: (x) => ask(x) });
  const rate = tag(sl.range, 'sim.timescale', 'bar.rate');
  bindLock(rate, gate, 'sim.timescale'); // the TIME slider waits for the lease only (taken while paused)
  const rateOut = el('output', { id: 'rate-out' }, '–'), rateMax = el('span', { class: 'muted' }, '');
  let kMax = null, top = 2, held = false; // top: the ceiling, log2; held: a hand on it (the asked rate: proto/inflight.js)
  const show_ = (k) => { put(rateOut, rateText(k)); rateOut.classList.toggle('capped', Math.log2(k) >= top - 1e-6); };
  const ask = (v) => onRate(2 ** v); // the send begins the wait (inflight.js)
  rate.addEventListener('pointerdown', () => { held = true; });
  window.addEventListener('pointerup', () => { held = false; });
  rate.addEventListener('dblclick', () => { const v = Math.min(0, logMax); sl.set(v); show_(2 ** v); ask(v); });
  const time = row('time', 'TIME', pause, rate, rateOut, rateMax);
  time.title = 'simulated time ÷ real time (log). Hatched: past what this computer runs (max); asked there, it runs as fast as it can. Double-click: 1× (or, when this computer cannot run 1×, its fastest)';

  // ---- TOOL (a sim's): what a press on the view does ----
  const toolBox = el('div', { class: 'tools' }); // Drag | Disturb: tools(router) fills it
  const world = row('world', 'TOOL', toolBox, endLoads);

  // ---- status: what was refused (say: assertive, policy.notice.say), else the lock's reason, else ready ----
  // a refusal's words hold for their time whatever the lock says (the lock is shown again when they clear): say is never hidden by lock()
  // two nodes, one shown at a time: a role change on a live node is not reliably announced, so the lock's line is always polite and a
  // refusal's words are always assertive (the say line is its own node)
  const lockLine = notice({ tag: 'div', className: 'status' });
  const sayLine = notice({ tag: 'div', className: 'status', level: 'assertive' });
  // a line steps aside by its class, never by `hidden`: a hidden node leaves the accessibility tree, and both live nodes must exist from load
  // (web/look/console.css collapses .collapsed: no box, no footprint)
  const collapse = (node, on) => node.classList.toggle('collapsed', on);
  collapse(sayLine.root, true);
  let why = null, said = false;
  const paintStatus = () => {
    if (said) return;
    const t = why ?? READY;
    lockLine.show(t);
    lockLine.root.dataset.tone = why ? 'lock' : 'ready';
    collapse(lockLine.root, false);
    sayLine.clear();
    collapse(sayLine.root, true);
  };
  paintStatus(); // the ready line is there from the start

  // ---- foot: the status, (a phone's Components), Ghost, View ▾, ⌘K ----
  const ghost = toggle({ label: 'Ghost', pressed: true, shape: 'pill', title: 'show the target pose (translucent)', onChange: (on) => onGhost(on) });
  const view = viewMenu({ show, feed, onReset });
  const foot = row('foot', null, lockLine.root, sayLine.root, tabs, ghost.root, view.button, palette);

  const root = el('nav', { class: 'console sys', 'data-kind': 'sim', 'aria-label': 'machine console' },
    machine?.head, row('driver', null, lease), machine?.link, time, world, foot);
  document.body.append(root, view.pop);
  // where what hangs from the top of the page starts (--bar-bottom: the paused badge, the rebuilt prompt): under the
  // console when it runs across the top (a phone), else the page's own top
  const bottom = () => {
    const r = root.getBoundingClientRect();
    setVar(document.documentElement, '--bar-bottom', `${r.left < window.innerWidth / 3 ? r.bottom : 0}px`);
  };
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(bottom).observe(root);

  /** @type {ReturnType<typeof seg> | null} */
  let toolSeg = null; // Drag | Disturb (tools)
  const say = (text) => {
    said = true;
    collapse(lockLine.root, true);
    collapse(sayLine.root, false);
    sayLine.show(text, { ms: policy.notice.say, onEnd: () => { said = false; paintStatus(); } });
    sayLine.root.dataset.tone = 'said';
  };
  return {
    root,
    // Drag | Disturb (the hands' tool), lit for the router's tool; Drag is dim where the plate cannot be dragged, its
    // title says why. A press here or M / D that the router refuses says why (say)
    tools(router) {
      // the pictogram as a node: gicons.js draws an SVG string, parsed here, never written as HTML
      const pic = (name) => document.importNode(new DOMParser().parseFromString(icon(name, 15), 'image/svg+xml').documentElement, true);
      const tool = (name, label) => el('span', { class: 'tool-l' }, pic(name), el('span', { class: 'lbl' }, label));
      // a press asks the router; the router's tool is what the choice shows (a refused press leaves it where it was)
      const s = seg({ options: [
        { id: 'move', label: tool('move', 'Drag'), title: 'Drag the plate to set the target (M)', refire: true },
        { id: 'disturb', label: tool('hand', 'Disturb'), title: 'Disturb: push the plate, ball, table (D)', refire: true }],
      size: 'sm', label: 'Tool', onChange: (t) => { const r = router.use(t); if (!r.ok && r.reason) say(r.reason); s.set(router.tool()); } });
      toolSeg = s;
      toolBox.append(s.root);
      router.onTool((t, can) => {
        s.set(t);
        s.button('move').classList.toggle('na', !can); // dim where the plate cannot be dragged; still a press that says why
        s.retitle('move', can ? 'Drag the plate to set the target (M)' : `Drag: ${router.reason() ?? 'not here'}`);
      });
    },
    loads(on) { acting = on; relock(endLoads); },
    // why the controls wait (null: none): the status line (the mode pills are Pose control's: modeswitch.js)
    lock(w) {
      why = isAbsent(w) ? null : w; // a control not on this rig is hidden where it is, no lock here
      paintStatus();
    },
    say,
    ghost: () => ghost.get(),
    // hello.sim: {kMax, disturb} | null (a real machine: no time, no tool); kind: hello.kind (sim | emu | real)
    configure(simInfo, kind = simInfo ? 'sim' : 'real') {
      root.dataset.kind = simInfo ? 'sim' : kind;
      kMax = simInfo?.kMax ?? null;
      time.hidden = world.hidden = !simInfo;
      endLoads.hidden = !simInfo?.disturb;
      if (machine?.link) machine.link.hidden = !!simInfo;
      if (toolSeg) toolSeg.button('disturb').hidden = !simInfo?.disturb;
      if (!kMax) return;
      logMax = Math.log2(kMax);
      sl.span(LO, logMax);
      inflight.drop('sim.timescale');
    },
    // every frame of a simulation: k the session's timescale, rtMax its ceiling (null: not measured yet)
    frame(k, rtMax) {
      if (!kMax) return;
      top = ceiling(kMax, rtMax);
      setVar(rate, '--cut', `${num(cut(top, logMax), 1)}%`);
      put(rateMax, rtMax == null ? '' : `max ${rateText(Math.min(kMax, rtMax))}`);
      if (held) return;
      const want = Math.min(logMax, Math.log2(inflight.askedValues('sim.timescale')?.k ?? k));
      if (Math.abs(sl.get() - want) > 1e-6) sl.set(want);
      show_(2 ** want);
    },
  };
}
