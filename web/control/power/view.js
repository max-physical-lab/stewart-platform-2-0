// The Machine window's word for a machine that no mode drives, {text, tone}. Pure. The words are web/control/gate/boardstate.js's.
import { rowOf } from '../gate/boardstate.js';
import { FAULT, STOPPED_STATE, stateOf } from 'hwc/control/gate/powerstate.js';

const MOTORS_ON = Object.freeze([STOPPED_STATE, FAULT]);
const UNKNOWN_VIEW = Object.freeze({ text: 'unknown', tone: 'alarm' });
/** Stopped, by a press or by a guard, with the motors still holding the plate: not off, and nothing to turn on. */
export const stillOn = (p) => !!p && p.motor !== 'off' && MOTORS_ON.includes(p.state) && p.drives.includes('on');

/** @param {{ state: string, drives: string[], motor?: string }} p host.power
 *  @param {{ word: string | null, tone: string | null } | null} [row] the state to word, the power state's own when not given */
export function powerView(p, row = rowOf(p.state)) {
  if (p.motor === 'off' && !p.drives.includes('on'))
    return { text: 'motor off', tone: 'cool' }; // the supply's switch: whatever the drives' last state says
  if (!row?.word)
    return UNKNOWN_VIEW;
  return { text: stillOn(p) ? `${row.word}, motors on` : row.word, tone: row.tone };
}

const NO_MACHINE = Object.freeze(['host_dead', 'no_board', 'port_held', 'refused', 'restarting', 'no_answer', 'link_down']);
/** The frame's word: the connection's while there is no machine to speak of, else what the motors do. */
export function machineView(f) {
  const state = f.board?.state, row = rowOf(state);
  if (NO_MACHINE.includes(state))
    return { text: row.word, tone: row.tone };
  const p = { drives: [], ...f.host.power, state: stateOf(f) };
  return powerView(p, state === 'tripped' ? row : rowOf(p.state));
}
/** Whether the frame's machine is one the host cannot reach: what its power says is the last word heard. */
export const outOfReach = (f) => NO_MACHINE.includes(f.board?.state);
