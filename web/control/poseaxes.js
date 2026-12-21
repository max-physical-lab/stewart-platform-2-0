// The pose's axes and the reach the machine can take (pose.js): the six axes with their units, and a usable reach (hello.space).

// The axes; each slider's track spans the machine's reach along it: the motion
// space's certified extremes (hello.space, motion_space JSON extents), from home.
export const AXES = [['x', 'mm'], ['y', 'mm'], ['z', 'mm'], ['roll', '°'], ['pitch', '°'], ['yaw', '°']];
// the axes' names and units apart (the routines page's form, diagram and plot, and the Pose chart, read them so)
export const AXIS_NAMES = Object.freeze(AXES.map(([name]) => name));
export const AXIS_UNITS = Object.freeze(AXES.map(([, unit]) => unit));
// a reach the tracks can take: two ends, each one finite number per axis (a missing or null entry is not one)
export const usableReach = (r) => Array.isArray(r) && r.length === 2 && r.every((v) => Array.isArray(v) && v.length === AXES.length && v.every(Number.isFinite));
