// powerView: the Power state as the page says it, {text, tone, say}. Pure: no DOM, no send. The status line (web/control/status.js)
// reads it too, so it lives beside the card rather than in it.
import { show } from 'hwc/ui/format.js';
import { words } from '../hostwords.js';
import { BOOTING, CLEARING, ENABLING, FAULT, OFF, ON, STOPPED_STATE } from '../gate/powerstate.js';

// power {state, drives, fault} -> {text, tone, say}
export function powerView(p) {
  const tripped = p.drives.some((d) => d === 'tripped');
  // the supply is switched off (a cold machine boots so): whatever the firmware's state word, the way on is the switch
  if (p.motor === 'off' && !p.drives.includes('on'))
    return { text: 'motor off', tone: 'cool', say: 'the motor supply is off: Motor on powers the drives, which boot in about 3 s' };
  switch (p.state) {
    case BOOTING:
      return { text: 'booting', tone: 'cool', say: 'configuring the drives, finding where each crank lies' };
    case OFF:
      return tripped ? { text: 'off', tone: 'hot', say: 'drives disabled; a leg is still tripped: Clear it, then Enable' }
      : { text: 'off', tone: 'cool', say: 'Enable holds the platform here, then pick a mode. Off: it rests where it fell.' };
    case ENABLING:
      return { text: 'enabling', tone: 'hot', say: 'each drive: zero here, enable, hold here' };
    case ON:
      return { text: 'on', tone: 'fine', say: `the host drives it: ${show(words.f5Hz)} Hz crank angles` };
    case STOPPED_STATE:
      return { text: 'stopped', tone: 'hot',
      say: 'braked and holding (F7). Enable resumes from here; Release lets it down' };
    case CLEARING:
      return { text: 'clearing', tone: 'hot',
      say: `the tripped drive re-enables itself ${show(words.clearWait, 1)} s after 0x3D, then is zeroed where it stands (or disabled again, from off)` };
    case FAULT:
      return { text: 'fault', tone: 'alarm',
      say: `${p.fault ?? 'fault'}; the other legs hold. Clear a stall trip, or Release (then Enable)` };
    default:
      return { text: p.state, tone: 'alarm', say: 'unknown state' };
  }
}
