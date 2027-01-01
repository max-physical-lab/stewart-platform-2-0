// Pose control (user 11-30: the Target window renamed, the mode switch moved in from the console, the Script window folded in):
// one card that switches the host's mode and holds the control the mode takes, one template a group:
//   Hold       idle: the host holds where it is; nothing to set
//   Streaming  stream: the six-axis template (pose.js: sliders on the motion space's live walls), streamed as it moves
//   Position   move: the same six-axis template, then speed and Go (move.js); script: the menu template (scriptcard.js)
//   Auto       balance: no manual control; what the control model needs and whether it may run (the host's readiness words)
// The groups and the modes are the host's (hello.modes, host/contract/modereg.py): one table on every kind (MIL, SIL, HIL).
import { inlineNote, stateWord } from 'hwc/control/notice/index.js';
import { gate } from 'hwc/control/modebar.js';
import { el } from 'hwc/control/ui.js';

const TEMPLATE = { idle: 'hold', stream: 'joystick', move: 'joystick', script: 'menu' }; // any other mode: auto

// desk: the library's; sw: modeSwitch (modeswitch.js); pose: posePanel; script: scriptCard
// slot: the Target window's one reason line (notice/index.js reasonSlot; main.js hands each card its lane). Priority, top to bottom: the
// joystick's (pose, rank 0), Go's (move, rank 1), the script menu's (script, rank 2), the Auto mode's (auto, rank 3), the mode pills'
// readiness (modes, rank 4: the first pill in the host's order that readiness locks, on show in Hold and Auto). The top-most lock's
// words show; the others keep their disabled state and titles only.
export function poseControl(desk, { sw, pose, script, ballDash = null, slot }) {
  const hold = el('p', { class: 'hint tmpl-hold' }, 'Pick a mode to move');
  // the Auto mode's missing words: the window's reason slot (rank 3), on show only in an Auto mode (no template of its own)
  let mode = null, summary = {};
  const autoOn = () => mode != null && (TEMPLATE[mode] ?? 'auto') === 'auto';
  const autoReason = slot.lane(3, { visible: autoOn });
  // the mode pills locked by readiness (rank 4, the lowest lane): the first in the host's order, its words; on show in Hold and Auto (in Script or Move, why Balance is locked is not the question: the pill's title says it)
  let order = [], lockedMode = null;
  const modesReason = slot.lane(4, { visible: () => lockedMode != null && (mode == null || mode === 'idle' || autoOn()) });
  const autoWhat = el('p', { class: 'hint' }, '');
  const auto = el('section', { class: 'tmpl-auto' }, autoWhat, ...(ballDash ? [ballDash.root] : []));
  const status = inlineNote(1); // the Target window's one status line (its refusals keep their own lines: move, script, pose)
  const slots = { hold, joystick: pose.root, menu: script.root, auto };
  const w = desk.add({ id: 'target', kind: 'card', title: 'Pose control', sizes: ['s', 'm'], widths: { s: 260, m: 300 },
    end: [...pose.end, script.mini], body: [sw.root, status.root, slot.root, hold, pose.root, script.root, auto] });
  return {
    window: w,
    status,
    /** hello.modes: each mode's summary (the Auto template's words) */
    hello(modes) {
      summary = Object.fromEntries((modes ?? []).map((m) => [m.name, m.summary]));
      order = (modes ?? []).map((m) => m.name);
    },
    /** the mode now: its template shown, the others hidden (the joystick's Go and lines are move.js's: main.js) */
    select(m) {
      mode = m;
      autoReason(null); // a new mode starts with no Auto words (a stale one never comes back)
      const t = TEMPLATE[m] ?? 'auto';
      for (const [k, node] of Object.entries(slots))
        node.hidden = k !== t;
      script.mini.hidden = t !== 'menu';
      for (const n of pose.end)
        n.hidden = t !== 'joystick';
      if (t === 'auto')
        stateWord(autoWhat, summary[m] ?? '');
      slot.repaint(); // the lanes on show follow the mode
    },
    /** readiness (hello.readiness / {type: readiness}): an Auto mode's missing words, under it */
    readiness(ready, state) {
      lockedMode = order.find((m) => !gate(ready, m).ok) ?? null;
      modesReason(lockedMode == null ? null : gate(ready, lockedMode, state).why);
      if (mode == null || (TEMPLATE[mode] ?? 'auto') !== 'auto')
        return;
      autoReason(gate(ready, mode, state).why ?? null);
    },
  };
}
