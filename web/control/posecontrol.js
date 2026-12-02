// Pose control (user 11-30: the Target window renamed, the mode switch moved in from the console, the Script window folded in):
// one card that switches the host's mode and holds the control the mode takes, one template a group:
//   Hold       idle: the host holds where it is; nothing to set
//   Streaming  stream: the six-axis template (pose.js: sliders on the motion space's live walls), streamed as it moves
//   Position   move: the same six-axis template, then speed and Go (move.js); script: the menu template (scriptcard.js)
//   Auto       balance: no manual control; what the control model needs and whether it may run (the host's readiness words)
// The groups and the modes are the host's (hello.modes, host/contract/modereg.py): one table on every kind (MIL, SIL, HIL).
import { inlineNote, reasonLine, stateWord } from './notice/index.js';
import { gate } from './modebar.js';
import { el } from './ui.js';

const TEMPLATE = { idle: 'hold', stream: 'joystick', move: 'joystick', script: 'menu' }; // any other mode: auto

// desk: the library's; sw: modeSwitch (modeswitch.js); pose: posePanel; script: scriptCard
export function poseControl(desk, { sw, pose, script }) {
  const hold = el('p', { class: 'hint tmpl-hold' }, 'Hold: the host holds the platform where it is. Pick Streaming or Position to move it.');
  const autoWhat = el('p', { class: 'hint' }, ''), autoWhy = reasonLine(); // the card's one reason line (form 5): the Auto mode's missing words
  autoWhy.root.classList.add('hint');
  const auto = el('section', { class: 'tmpl-auto' }, autoWhat, autoWhy.root);
  const status = inlineNote(1); // the Target window's one status line (its refusals keep their own lines: move, script, pose)
  const slots = { hold, joystick: pose.root, menu: script.root, auto };
  const w = desk.add({ id: 'target', kind: 'card', title: 'Pose control', sizes: ['s', 'm'], widths: { s: 260, m: 300 },
    end: [...pose.end, script.mini], body: [sw.root, status.root, hold, pose.root, script.root, auto] });
  let mode = null, summary = {};
  return {
    window: w,
    status,
    /** hello.modes: each mode's summary (the Auto template's words) */
    hello(modes) { summary = Object.fromEntries((modes ?? []).map((m) => [m.name, m.summary])); },
    /** the mode now: its template shown, the others hidden (the joystick's Go and lines are move.js's: main.js) */
    select(m) {
      mode = m;
      const t = TEMPLATE[m] ?? 'auto';
      for (const [k, node] of Object.entries(slots)) node.hidden = k !== t;
      script.mini.hidden = t !== 'menu';
      for (const n of pose.end) n.hidden = t !== 'joystick';
      if (t === 'auto') stateWord(autoWhat, `${m}: ${summary[m] ?? ''} · no manual control while it runs`);
    },
    /** readiness (hello.readiness / {type: readiness}): an Auto mode's missing words, under it */
    readiness(ready) {
      if (mode == null || (TEMPLATE[mode] ?? 'auto') !== 'auto') return;
      autoWhy.set(gate(ready, mode).why ?? null);
    },
  };
}
