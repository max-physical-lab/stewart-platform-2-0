// Collision (a Calibration window, user 11-30) and the Show controls (the System panel's: the System panel's module) of
// the user's control page.
// Collision: the target pose (the ghost) checked by the host on its own IK
// (inspect.js report, space/ in Python: parts, joint limits, near misses), Live (after every settled move) or
// Off (on Check now) — liveswitch.js, as the vision calibration's — and shown as a heat map at the target
// (heat.js);
// the real model is never moved or recolored, so a running simulation is
// undisturbed. Each finding in the list turns the camera to it. A pending or
// shown result is dropped when the target moves. Show: one subsystem alone
// (the others hidden or ghosted), or a part picked on the model (pick.js).
import { setVar } from './style.js';
import { GHOST } from '../shared/inspect.js';
import { makeHeat } from './heat.js';
import { liveSwitch } from './liveswitch.js';
import { button, buttons, checkbox, el, num, select } from './ui.js';
import { inlineNote } from './notice/index.js';

// 'legs/leg_1/rod/end_plate_a' -> ['L1', 'rod/end_plate_a']
const split = (name) => {
  const m = /^legs\/leg_(\d+)\/(.*)$/.exec(name);
  return m ? [`L${m[1]}`, m[2]] : ['', name];
};
function pairText(a, b) {
  const [la, pa] = split(a), [lb, pb] = split(b);
  return la === lb ? `${la} ${pa} ↔ ${pb}` : `${la} ${pa} ↔ ${lb} ${pb}`.trim();
}
const hitText = (c) => (c.kind === 'joint'
  ? `L${c.leg} ${c.joint} ${num(c.qDeg, 1)}° past ${num(c.limitDeg, 1)}° · ${pairText(c.a, c.b)}`
  : pairText(c.a, c.b));
const nearText = (n) => `${num(n.d, 2)} mm · ${pairText(n.a, n.b)}`;
// the minimum clearance in mm. A penetration too small to show (−0.004) keeps its sign: "0.00 mm" would read as contact, not a collision
export const clearText = (v) => `${v < 0 && num(v, 2) === '0.00' ? '-0.00' : num(v, 2)} mm`;

// getPose() -> the target; onResult(verdict) with 'clear' | 'collides' | 'unreachable' | null (stale);
// focus(point) turns the camera to a finding; onShow() follows a change of what is shown.
export function inspectPanel(app, getPose, { onResult = (..._a) => {}, focus = (..._a) => {}, onShow = (..._a) => {} } = {}) {
  const { collision, parts, rig } = app;
  const heat = makeHeat(app);
  const item = (text, at) => el('li', {}, button(text, () => focus(at), { variant: 'quiet', title: `${text} · look at it` }));
  let pattern = '**', ghost = false, gen = 0; // gen: a deferred check from before clear() is dropped

  const result = inlineNote(2), list = el('ul', { class: 'list hits' }); // both keep their height
  // the legend is drawn from the heat map's own scale (the answer's, with the host's clearance stop): the two cannot disagree;
  // hidden until an answer comes, it keeps its place (the card's height stays)
  const ramp = el('div', { class: 'ramp' }), ticks = el('div', { class: 'ticks' });
  const legend = el('div', { class: 'heat-legend' }, ramp, ticks);
  const paintLegend = ({ gradient, ticks: marks }) => {
    setVar(ramp, '--ramp', gradient);
    ticks.replaceChildren(...marks.map(([t, x]) => setVar(el('span', {}, t), '--tick-x', `${num(x, 1)}%`)));
  };
  const showLegend = (on) => {
    legend.classList.toggle('off', !on);
  };
  async function check() {
    const my = ++gen, pose = getPose();
    result.set('checking…');
    list.replaceChildren();
    heat.clear();
    showLegend(false);
    let rep;
    try {
      rep = await collision.report(pose); // the host's first answer also builds its collision meshes (~1 s)
    } catch (e) {
      if (my === gen) {
        result.set(`no check: ${e.message}`, 'bad');
        onResult(null);
      }
      return;
    }
    if (my !== gen)
      return;
    if (!rep.ok) {
      result.set(`unreachable (leg ${rep.unreachable})`, 'bad');
      onResult('unreachable');
      return;
    }
    const n = rep.collisions.length;
    const clear = rep.minClearance === Infinity ? '> margin everywhere' : clearText(rep.minClearance);
    const m = rep.near.length, nearly = m ? ` · ${m} near miss${m > 1 ? 'es' : ''}` : ''; // the list shows 3 rows
    const text = `${n ? `target: ${n} collision${n > 1 ? 's' : ''}` : `target: no collisions · min clearance ${clear}`}${nearly}`;
    result.set(text, n ? 'bad' : rep.near.length ? 'warn' : 'ok');
    // near misses too: the heat map paints them either way
    list.replaceChildren(...rep.collisions.map((c) => item(hitText(c), c.at)),
      ...rep.near.slice(0, 5).map((x) => item(nearText(x), x.at)));
    // the host's heat field comes later (heat.js); a clear() or a new check drops it
    heat.show(pose).then((h) => {
      if (!h)
        return;
      if (h.scale && (n || rep.near.length)) {
        paintLegend(h.scale);
        showLegend(true);
      }
      legend.title = `${h.facets} heat facets on ${h.parts} parts, ${h.ms} ms`;
    },
      (e) => {
        if (my === gen)
        result.set(`${text} · heat map failed: ${e.message}`, 'warn');
      });
    onResult(n ? 'collides' : 'clear');
  }

  function clear() {
    gen++;
    result.set('');
    list.replaceChildren();
    heat.clear();
    showLegend(false);
    onResult(null);
  }

  function applyView() {
    if (pattern === '**')
      parts.reset();
    else parts.isolate(pattern, ghost ? GHOST : 0);
    heat.sync();
    onShow();
  }

  const now = button('Check now', check, { variant: 'primary' });
  const auto = liveSwitch({ key: 'stewart.collision.live', initial: true, titles: { live: 'check the target after every settled move',
    off: 'check on Check now only' }, onChange: (live) => {
      now.hidden = live;
      if (live)
      check();
    } });
  const legs = rig.legs.map((_, i) => [`legs/leg_${i}`, `leg ${i}`]);
  const show = select('show', [['**', 'everything'], ...legs, ['platform', 'moving plate'],
    ['frame', 'frame'], ['legs/*/drive', 'drives (motor + gearbox)']], pattern,
  (p) => {
    pattern = String(p ?? '');
    dropPicked();
    applyView();
  }); // select's value: the option's own (a string here)
  const ghosted = checkbox('ghost the rest instead of hiding', false, (g) => {
    ghost = g;
    applyView();
  });
  const menu = show.root.querySelector('select');
  // Show any pattern (a picked part): listed under `label` while it is shown.
  const dropPicked = () => {
    const o = /** @type {HTMLOptionElement | null} */ (menu.querySelector('option[data-picked]'));
    if (o && o.value !== pattern)
    o.remove();
  };
  function showPattern(p, label = p) {
    menu.querySelector('option[data-picked]')?.remove();
    if (![...menu.options].some((o) => o.value === p)) {
      const o = el('option', { value: p, 'data-picked': '' }, label);
      menu.append(o);
    }
    menu.value = pattern = p;
    applyView();
  }

  return {
    // the Collision card's body (nodes; main.js puts it on the desk)
    collide: [auto.root, buttons(now, button('Clear', clear)), result.root, legend, list],
    showControls: [show.root, ghosted.root],
    onPose: clear, // a result must not outlive the target it was for
    onSettle: () => {
      if (auto.get())
      check();
    },
    check,
    clear,
    show: showPattern,
    shown: () => pattern,
  };
}
