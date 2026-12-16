// TargetController (Phase 5): the page's target as it agrees with the host. Whose target the sliders show (leader: who leads; adopter:
// the host's target taken when a slider mode is entered or another page sets one), the dragged plate's settling after a drop (settler),
// the asks held while paused (paused), a machine built anew under the page (machine). Those factories are pure and tested in
// sync.js (leader, adopter, paused, machine) and dragmath.js (settler); this module is the one owner that uses them. No DOM: the
// windows are the injected `fx`.
//
// STATE DIAGRAM (states × events; tests/control_target_controller.test.mjs holds each row)
//   states of the target (per page): LEADING (the target is this page's: its own input, sent or not yet), FOLLOWING (the host's target
//   is drawn: another page's or nobody's), ADOPTING (a slider mode entered, the host's first frame in it not seen yet: the sliders
//   take the host's target then), PAUSED (the simulation is paused: nothing is sent, the ask waits for Resume), IDLE (not a slider mode:
//   the ghost is the host's target).
//   events and their effects:
//     stream(p)            PAUSED: nothing sent, false; else sent: LEADING (lead.sent, adopt.sent), the drop settles cancelled
//     sentOwn()            a Go or a stream was sent by this page: LEADING (the lead and the adoption both note it)
//     enter(mode)          ADOPTING in a slider mode (adopter.enter); IDLE: the adoption dropped (adopter.drop)
//     frame(host, …)       slider mode, on: the host's target is adopted when it is not this page's (adopter.see); stream: a dropped
//                          plate's settled target is adopted when it moved (settler.see); idle: the ghost is the host's target
//     resumed(mode)        PAUSED → running: a page that leads in Stream retells its target; an ask held while paused is made (once)
//     hello(you)           the session: the leader knows its id
//   an ask made while paused is held for Resume (sync.js askRanges marks `wanted`); a rebuilt machine is ModeController's (rebuilt).
//
// fx: streamTo(p) the stream's send (cmd.run 'stream'); paused() → bool; retell(); ask(). frame() returns the pose to adopt; main applies it.

import { adopter, leader, machine, paused } from '../sync.js';
import { settler } from '../dragmath.js';
import { isSlider } from './modeController.js';

/**
 * @param {{ streamTo: (p: number[]) => void, paused: () => boolean, retell: () => void, ask: () => void }} fx
 */
export function createTargetController(fx) {
  const lead = leader(), adopt = adopter(), dropped = settler(), wanted = paused(), built = machine();
  return {
    lead, adopt, dropped, wanted, built,
    /** the target streamed in Stream (or the drag's): false while paused (the host would refuse it; the page keeps leading) */
    stream(p) {
      if (fx.paused())
        return false;
      dropped.cancel();
      lead.sent();
      adopt.sent();
      fx.streamTo(p);
      return true;
    },
    /** a Go (Move) this page sent: this page leads and the adoption is no longer the host's */
    sentOwn() {
      lead.sent();
      adopt.sent();
    },
    /**
     * one frame's target decisions, in the order the page applies them: returns what to show, not the windows' calls
     * {adopt: the pose the sliders take from the host (or null), settle: the settled drop's pose (or null), ghost: [target, joints] when the
     * ghost draws the host's target (not a slider mode) or null}. mode, on (the machine is on), current: the sliders' pose now.
     */
    frame(host, { mode, on, current }) {
      const slider = isSlider(mode);
      const mine = slider && (lead.leads(host.targetBy) || (mode === 'move' && host.targetBy == null));
      const took = slider && on ? adopt.see(host, mine) : null;
      const now = took ?? current;
      const settled0 = mode === 'stream' && on ? dropped.see(host.walking ? null : host.target) : null;
      const settle = settled0 && settled0.some((x, k) => Math.abs(x - now[k]) > 1e-6) ? settled0 : null;
      return { adopt: took ?? null, settle, ghost: slider ? null : [host.target, host.targetJoints] };
    },
    /** a slider mode entered (ModeController): it takes the host's target from its first frame in it */
    enter(mode) {
      if (isSlider(mode))
      adopt.enter(mode); else
      adopt.drop();
    },
    /** a non-slider mode: the host's target is the ghost's, the adoption dropped */
    drop() {
      adopt.drop();
    },
    /** the simulation resumed: in Stream a page that leads tells its target again; a held ask is made once */
    resumed(mode) {
      if (mode === 'stream')
        fx.retell();
      if (wanted.take())
        fx.ask();
    },
    /** a new session's hello: the leader's id, the adoption's and the drop's pending state start again */
    hello(you) {
      lead.hello(you);
    },
    /** the stream's wall and walk: the settled drop of a plate is armed at its drop (main's onDrop) */
    armDrop() {
      dropped.arm();
    },
  };
}
