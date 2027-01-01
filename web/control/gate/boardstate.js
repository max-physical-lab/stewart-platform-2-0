// The host's board states (host/safety/boardstate.py STATES, frame.board.state) as the page shows them: ONE table, a row per host state.
// tests/control_boardstate.test.mjs pins the rows to tests/board_states.json (the host's own copy) and to docs/architecture.md's table.
//   word, tone: the state's word on the Machine window; null: the state does not say what the motors do, so the power state's own row does
//   alarm: what is wrong, null when the word says it all or nothing is; {n}: the legs the host names
//   out: the way out the window offers beside the power buttons: 'calibrate' (a simulated machine has no camera: 'restart'), 'dismiss' or null
// A standing hold (host.power.held) is coded with these names too, so a hold on a machine that is on reads the same row.
const row = (word, tone, alarm = null, out = null) => Object.freeze({ word, tone, alarm, out });
export const BOARD = Object.freeze({
  host_dead: row('controller stopped', 'alarm'),
  no_board: row('not plugged in', 'hot'),
  port_held: row('in use elsewhere', 'hot'),
  refused: row('setup problem', 'alarm'),
  restarting: row('restarting', 'cool'),
  no_answer: row('not responding', 'alarm'),
  link_down: row('disconnected', 'alarm'),
  no_motor_power: row(null, null, 'Motors not responding'),
  legs_unread: row(null, null, 'Leg {n} not responding'),
  booting: row('starting', 'cool'),
  fault: row('safety stop', 'alarm', 'Safety stop'),
  enabling: row('turning on', 'hot'),
  clearing: row('clearing', 'hot'),
  pose_unknown: row(null, null, 'Position unknown', 'calibrate'),
  position_lost: row(null, null, 'Leg {n} position lost', 'calibrate'),
  turn_doubt: row(null, null, 'Position not confirmed', 'calibrate'),
  rotation_alarm: row(null, null, 'Machine turned, or a leg slipped', 'dismiss'),
  cal_pending: row(null, null, 'Controller needs a restart'),
  off: row('off', 'cool'),
  tripped: row('safety stop', 'alarm', 'Safety stop'),
  stopped: row('stopped', 'hot'),
  on: row('on', 'fine'),
  running: row('running', 'hot'),
});

/** The row of a state's name, null for one the page does not know. */
export const rowOf = (name) => (typeof name === 'string' && Object.hasOwn(BOARD, name) ? BOARD[name] : null);

/** An alarm's text with its legs: 'Leg {n} …' says one, several or none known. */
export function withLegs(text, legs) {
  if (!text.startsWith('Leg {n}'))
    return text;
  const rest = text.slice('Leg {n}'.length);
  if (!legs?.length)
    return `A leg${rest}`;
  return `${legs.length === 1 ? 'Leg' : 'Legs'} ${legs.join(', ')}${rest}`;
}

/** The board states that mean there is no machine to speak of (the connection's word shows): power/view.js's NO_MACHINE. */
export const NO_MACHINE = Object.freeze(['host_dead', 'no_board', 'port_held', 'refused', 'restarting', 'no_answer', 'link_down']);
