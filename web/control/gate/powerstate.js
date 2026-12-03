// The power-state vocabulary: ONE owner on the page. The host reports the machine's state as `host.power.state` (host/link/wiremsg.py
// POWER_STATES, the firmware's fw_state order); the page reads that value, never display text. A value the page does not know, or a
// frame that has none, is 'unknown', and 'unknown' is never a stopped state: a row that needs off/stopped or on/stopped locks on it.
// tests/control_powerstate.test.mjs pins STATES, the Stop set and the need sets to tests/power_states.json (the host's own copy).
// every host state by its name: a consumer compares and switches on these, never on the literal (audit-5)
export const BOOTING = 'booting';
export const OFF = 'off';
export const ENABLING = 'enabling';
export const ON = 'on';
export const STOPPED_STATE = 'stopped'; // the state; STOPPED below is the Stop set
export const FAULT = 'fault';
export const CLEARING = 'clearing';
export const STATES = Object.freeze([BOOTING, OFF, ENABLING, ON, STOPPED_STATE, FAULT, CLEARING]);
export const UNKNOWN = 'unknown';
// the states in which a Stop is answered by a frame: the machine is not driving. The enable guard's off and stopped (host/safety/
// powerrules.py), plus fault: the firmware's STOP on a fault keeps the state fault and brakes the drives (fw_power.c), so a fault frame
// after a Stop means the machine stopped.
export const STOPPED = Object.freeze([OFF, STOPPED_STATE, FAULT]);
// the states a verb row's `power` need admits (host/contract/verbs.py: any | on | off | off-or-stopped | on-or-stopped); `any` has no set
const NEEDS = Object.freeze({ on: Object.freeze([ON]), off: Object.freeze([OFF]), 'off-or-stopped': Object.freeze([OFF, STOPPED_STATE]),
  'on-or-stopped': Object.freeze([ON, STOPPED_STATE]) });

// a state value as the host sent it: one of STATES, or 'unknown' (garbage, a missing value)
export const stateValue = (v) => (STATES.includes(v) ? v : UNKNOWN);
// the state a frame reports: frame.host.power.state (host/session/hostframe.py), or 'unknown' when the frame has none
export const stateOf = (frame) => stateValue(frame?.host?.power?.state);
// whether the machine is on (its drives driven): only a frame that says 'on'. A frame with no state is not on: nothing to drive, no target (fail closed)
export const machineOn = (frame) => stateOf(frame) === ON;
// whether a row's need admits a state: any admits every state (unknown included); a need the page does not know admits nothing (fail closed)
export const needKnown = (need) => need === 'any' || Object.hasOwn(NEEDS, need);
export const needMet = (need, state) => (need === 'any' ? true : Object.hasOwn(NEEDS, need) && NEEDS[need].includes(state));
