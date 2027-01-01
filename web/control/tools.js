// This machine's tools of a press on the 3D view: the router (hwc/control/pointer.js) and the console's TOOL row take this list.
import { DRAG_TOOL } from 'hwc/control/pointer.js';

export const TOOLS = Object.freeze([
  { ...DRAG_TOOL, title: 'Drag the plate to set the target (M)' },
  // `sim`: offered only where the hello's world has it (hello.sim.disturb)
  { id: 'disturb', key: 'd', icon: 'hand', label: 'Disturb', title: 'Disturb: drag, rotate or hit the plate and the ball (D)', sim: 'disturb' },
]);
