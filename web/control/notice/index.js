// The page's feedback in five legal forms (Phase 3c). Nothing else under web/control writes a message's role, a live region or a
// message's timer: tests/control_notice_ast.test.mjs holds that. A card, the console, the Now panel and the desk speak through these.
//   1 note      inlineNote(lines) (note.js): a card's line of its last command's words. set(text, tone): a result, not announced; tone 'bad' is a
//               refusal (or the E-stop cue's words): role=alert until the next set() or clear().
//   2 progress  progress({ live }) (progress.js): a host job's bar and its words (the kit's progressRow). Not live by default: a job's
//               words change per frame (a percent, the seconds), and a live region would read each one. live: true only where the words are
//               milestones (a stage, no percent: the bar carries it).
//   3 state     busy / busyAnnounce (state.js): a control's busy label and its start and its end, through the kit's one announcer (hwc
//               busy_announce.js); stateWord(node, text): a readout's state word (a Now word, a badge), plain text.
//   4 notice    notice({ level, ms }) (notice.js): a transient message. level polite (role=status) or assertive (role=alert). ms: it clears after
//               that long; 0 holds until the next show or clear. The console's status row, the Now alarm and the desk's toast are notices.
//   5 reason    reasonSlot() / reasonLine() / bindReason() (reason.js): the one persistent line per window that says why a control waits.
// The timings are policy.notice (policy.js), passed by each caller. The live regions are the nodes' own role attribute, set only by role.js.
// One file per form; the role writer is role.js. This index re-exports the page's feedback API and lists the forms.
export { inlineNote } from './note.js';
export { progress } from './progress.js';
export { arming, busy, busyAnnounce, isBusy, stateWord } from './state.js';
export { liveNode, notice } from './notice.js';
export { bindReason, reasonLine, reasonSlot } from './reason.js';
export { LEVEL_ROLE } from './role.js';

export const FORMS = Object.freeze(['note', 'progress', 'state', 'notice', 'reason']);
