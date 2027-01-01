// What this machine hands hwc's Machine window (hwc/control/power.js powerCard), for page.js and the card's tests.
import { num } from 'hwc/control/ui.js';
import { calibrateButton, calibrating, dismissButton, failureOf, lost, offered, restartButton, slidOf, stepOf, trouble } from './recovery.js';

const AWAY = 0.1; // mm, deg: nearer the target than this it is there, and nothing is said

export const POWER_RIG = Object.freeze({
  recovery: { calibrateButton, dismissButton, restartButton, calibrating, trouble, failureOf, offered, slidOf, stepOf, lost },
  checking: 'Checking the legs: the plate moves about 3 mm',
  titles: { enable: 'Hold here with the motors on. From off, the plate first moves about 3 mm and back',
    release: 'Let go of the plate', motorOn: "Cut the motors' power: the plate sinks" },
  actuators: Array.from({ length: 6 }, (_, i) => `L${i}`),
  offTarget: (s) => (Math.max(s.dist ?? 0, s.deg ?? 0) >= AWAY ? `${num(s.dist, 2)} mm · ${num(s.deg, 1)}° off target` : ''),
});
