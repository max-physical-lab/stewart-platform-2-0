// The agent page's ?pose= (web/main.js): six numbers x,y,z,roll,pitch,yaw, zero when absent. A typo throws (hwc's
// numsFromParam): an empty field is never read as 0, which would move the plate to another pose.
import { numsFromParam } from 'hwc/agent.js';

export function poseParam(text) {
  return text ? numsFromParam(text, 'pose') : [0, 0, 0, 0, 0, 0];
}
