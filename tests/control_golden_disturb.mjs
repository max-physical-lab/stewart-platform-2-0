// The Disturb actions' rows (control_golden_messages.mjs spreads them into GOLDEN): Drag (plate, ball), Rotate and Hit (plate, ball), each run
// through the hand's gesture (control_golden_drivers.mjs `hand`), plus the stream's pacing and the rounding rows (a 45° drag, a tilted
// plate's normal) that the 3- and 4-digit mutants change. The messages are what the link sent, pinned at the review.
const sim = (action, fields) => ({ type: 'sim', action, ...fields });
const start = (kind, extra = {}) => sim('disturb', { kind, ...extra });
const level = (...vec) => sim('stream', { vec });
const end = sim('stream', { end: true });
const DRAG = start('drag', { point: [0, 0] });

export const DISTURB_ROWS = [
  { id: 'disturb.drag', control: 'Drag: a drag on the plate', trigger: 'press, drag past the threshold, release: start (kind drag, the press point), the level, end', messages: [DRAG, level(3, 0, 0), end], driven: 'page' },
  { id: 'disturb.drag-beat', control: 'Drag: the hand resting', trigger: "a drag held still for 600 ms: the level repeats on a beat (three of 200 ms) so the host's TTL never lapses", messages: [DRAG, level(3, 0, 0), level(3, 0, 0), level(3, 0, 0), level(3, 0, 0), end], driven: 'page' },
  { id: 'disturb.throttle', control: 'stream throttle (SEND_MS 33)', trigger: 'moves at 1010, 1040, 1045, 1100 ms: the 1040 move waits its timer (33 ms from the first, not 40), the 1045 move queues behind it, the 1100 move is past the window and sends at once', messages: [DRAG, level(1, 0, 0), level(2, 0, 0), level(4, 0, 0), end], driven: 'page' },
  { id: 'disturb.throttle-last', control: 'stream throttle: the last value is sent on release', trigger: 'a move inside the throttle window, then release: the queued level is sent before the end', messages: [DRAG, level(1, 0, 0), level(2, 0, 0), end], driven: 'page' },
  { id: 'disturb.diag-drag', control: 'rounding · a 45° drag', trigger: "a 45° drag: the level's vector at 4 decimals (not 3)", messages: [DRAG, level(2.9981, 2.9981, 0), end], driven: 'page' },
  { id: 'disturb.ball.drag', control: 'ball · Drag: a drag on the ball', trigger: 'a drag on the ball: start (target ball, no point), the level, end', messages: [start('drag', { target: 'ball' }), level(3, 0, 0), end], driven: 'page' },
  { id: 'disturb.rotate', control: "Rotate: a sweep about the plate's centre", trigger: 'the pointer sweeps a quarter turn about the centre (the full torque): start (kind rotate), the level about +z, end', messages: [start('rotate'), level(0, 0, 1), end], driven: 'page' },
  { id: 'disturb.rotate-back', control: 'Rotate: a sweep the other way', trigger: 'a quarter turn backwards: the level about -z', messages: [start('rotate'), level(0, 0, -1), end], driven: 'page' },
  { id: 'disturb.hit', control: 'Hit: a click on the plate', trigger: 'press and release at once (25 ms held): the impulse, down onto the plate', messages: [start('hit', { target: 'plate', size: 0.208, point: [0, 0], dir: [0, 0, -1] })], driven: 'page' },
  { id: 'disturb.hit-tilt', control: 'rounding · a click on a tilted plate', trigger: "a click on a tilted plate: the normal's direction at 4 decimals (-0.1235, not -0.124)", messages: [start('hit', { target: 'plate', size: 0.208, point: [0, 0], dir: [-0.1235, 0, -0.992] })], driven: 'page' },
  { id: 'disturb.ball.hit', control: 'ball · Hit: a click on the ball', trigger: 'a click on the ball: the impulse along the way away from the hand (+x), no point', messages: [start('hit', { target: 'ball', size: 0.208, dir: [1, 0, 0] })], driven: 'page' },
];
