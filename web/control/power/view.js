// The power state as the page words it, {text, tone}. Pure.
import { BOOTING, CLEARING, ENABLING, FAULT, OFF, ON, STOPPED_STATE } from '../gate/powerstate.js';

const VIEW = Object.freeze({
  [BOOTING]: { text: 'starting', tone: 'cool' },
  [OFF]: { text: 'off', tone: 'cool' },
  [ENABLING]: { text: 'turning on', tone: 'hot' },
  [ON]: { text: 'on', tone: 'fine' },
  [STOPPED_STATE]: { text: 'stopped', tone: 'hot' },
  [CLEARING]: { text: 'clearing', tone: 'hot' },
  [FAULT]: { text: 'safety stop', tone: 'alarm' },
});

/** @param {{ state: string, drives: string[], motor?: string }} p host.power */
export function powerView(p) {
  if (p.motor === 'off' && !p.drives.includes('on'))
    return { text: 'motor off', tone: 'cool' }; // the supply's switch: whatever the drives' last state says
  return VIEW[p.state] ?? { text: 'unknown', tone: 'alarm' };
}
