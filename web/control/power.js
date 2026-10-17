// Power card (first of the controls, every mode; it never folds: Stop stays
// in reach): the machine's power as the
// host reports it (frame host.power: the firmware's state, each drive's,
// the fault; host/firmware.py) and its four commands — Enable, Release,
// Stop (E-stop: F7, braked and holding), Clear (stall trips). Which ones a
// state takes is the firmware's rule (can(), host/fwpower.py); the host
// refuses the rest anyway.
// While the machine is not on, no mode drives it: the mode pills wait.
import { button, buttons, card, el, note } from './ui.js';

export const CAN = {
  enable: ['off', 'stopped'], release: ['on', 'stopped', 'fault'],
  stop: ['on', 'enabling', 'fault', 'clearing'], clear: ['fault'],
};
const tripped = (p) => p.drives.some((d) => d === 'tripped');
// whether power {state, drives, clearable} takes the action (the host says whether a clear would)
export const can = (action, p) => (action === 'clear' ? !!p.clearable
  : CAN[action].includes(p.state) && !(action === 'enable' && tripped(p)));

// power {state, drives, fault} -> {text, tone, say}: pure (status.js uses it too).
export function powerView(p) {
  switch (p.state) {
    case 'booting': return { text: 'booting', tone: 'cool', say: 'configuring the drives, finding where each crank lies' };
    case 'off': return tripped(p) ? { text: 'off', tone: 'hot', say: 'drives disabled; a leg is still tripped: Clear it, then Enable' }
      : { text: 'off', tone: 'cool', say: 'drives disabled: the platform rests where it fell. Enable holds it there, then pick a mode' };
    case 'enabling': return { text: 'enabling', tone: 'hot', say: 'each drive: zero here, enable, hold here' };
    case 'on': return { text: 'on', tone: 'fine', say: 'the host drives it: 800 Hz crank angles' };
    case 'stopped': return { text: 'stopped', tone: 'hot',
      say: 'braked and holding (F7). Enable resumes from here; Release lets it down' };
    case 'clearing': return { text: 'clearing', tone: 'hot',
      say: 'the tripped drive re-enables itself 1.4 s after 0x3D, then is zeroed where it stands (or disabled again, from off)' };
    case 'fault': return { text: 'fault', tone: 'alarm',
      say: `${p.fault ?? 'fault'}; the other legs hold. Clear a stall trip, or Release (then Enable)` };
    default: return { text: p.state, tone: 'alarm', say: 'unknown state' };
  }
}

// send(msg): to the host (link.js).
export function powerCard(send) {
  // the sentence keeps three lines whatever the state (look/components.css .keep3): the cards below stay put
  const state = el('span', { class: 'big' }, '–'), say = el('p', { class: 'hint keep3' }, '');
  const legs = el('div', { class: 'legs' });
  const status = note();
  const act = (label, action, title, primary = false) =>
    Object.assign(button(label, () => { status.set(''); send({ type: 'power', action }); }, primary), { title });
  const btn = {
    enable: act('Enable', 'enable', 'zero each drive where it stands, enable it, hold there', true),
    release: act('Release', 'release', 'disable the drives at rest: the platform falls onto its stops'),
    stop: act('Stop', 'stop', 'E-stop: brake every drive to rest (F7) and hold'),
    clear: act('Clear', 'clear', 'clear a stall trip (0x3D): the drive re-enables in 1.4 s'),
  };
  btn.stop.classList.add('danger');
  let last = '';

  return {
    root: card('Power', state, say, legs, buttons(...Object.values(btn)), status.root),
    // host.power {state, drives, fault} | undefined (a host without power)
    frame(p) {
      const key = p ? `${p.state}|${p.drives.join()}|${p.fault}` : '';
      if (key === last) return;
      last = key;
      const v = p ? powerView(p) : { text: '–', tone: '', say: '' };
      state.textContent = v.text;
      state.className = `big ${v.tone}`;
      say.textContent = say.title = v.say;
      legs.replaceChildren(...(p?.drives ?? []).map((d, i) => el('span', { class: `leg ${d}`, title: d }, `L${i}`)));
      for (const [a, b] of Object.entries(btn)) b.disabled = !p || !can(a, p);
    },
    failed: (msg) => status.set(msg, 'bad'),
  };
}
