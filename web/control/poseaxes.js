// This machine's target axes (hwc/control/axes.js): the platform pose, driven by cranks. Imported for its effect.
import { setAxes } from 'hwc/control/axes.js';

setAxes([['x', 'mm'], ['y', 'mm'], ['z', 'mm'], ['roll', '°'], ['pitch', '°'], ['yaw', '°']], { actuator: 'crank', limb: 'leg' });
