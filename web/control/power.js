// Power (first of the controls, every mode; Stop stays in every size): the machine's power as the host reports it (frame host.power:
// the firmware's state, each drive's, the fault; host/firmware.py) and its
// four commands — Enable, Release, Stop (E-stop: F7, braked and holding),
// Clear (stall trips). Which ones a state takes is the firmware's rule
// (can(), host/fwpower.py); the host refuses the rest anyway.
// While the machine is not on, no mode drives it: the mode pills wait.
import { words } from './hostwords.js';
import { button, el, note } from './ui.js';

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
    case 'on': return { text: 'on', tone: 'fine', say: `the host drives it: ${words.f5Hz} Hz crank angles` };
    case 'stopped': return { text: 'stopped', tone: 'hot',
      say: 'braked and holding (F7). Enable resumes from here; Release lets it down' };
    case 'clearing': return { text: 'clearing', tone: 'hot',
      say: `the tripped drive re-enables itself ${words.clearWait.toFixed(1)} s after 0x3D, then is zeroed where it stands (or disabled again, from off)` };
    case 'fault': return { text: 'fault', tone: 'alarm',
      say: `${p.fault ?? 'fault'}; the other legs hold. Clear a stall trip, or Release (then Enable)` };
    default: return { text: p.state, tone: 'alarm', say: 'unknown state' };
  }
}

// The Power window (the desk's, a card; it never collapses past its Stop:
// small, the state, a dot per drive and Stop; medium, a cell per drive, the
// sentence, and every command). Enable becomes Clear while a drive is
// tripped and the host says a clear would take. send(msg): to the host (link.js).
export function powerCard(desk, send) {
  const word = el('span', { class: 'pword', 'data-c': 'also' }, '–');
  const dots = el('span', { class: 'legdots', 'data-only': 's', 'data-c': 'also' });
  const cells = el('div', { class: 'cells legs6', 'data-min': 'm' });
  const say = el('p', { class: 'hint keep2', 'data-min': 'm' }, '');
  const status = note();
  const act = (label, action, title) => {
    const b = button(label, () => { status.set(''); send({ type: 'power', action: b.dataset.action }); });
    b.title = title;
    b.dataset.action = action;
    return b;
  };
  const enable = act('Enable', 'enable', 'zero each drive where it stands, enable it, hold there');
  const release = act('Release', 'release', 'disable the drives at rest: the platform falls onto its stops');
  const stop = act('E-stop', 'stop', 'brake and hold: every drive brakes to rest (F7) and holds');
  stop.classList.add('danger');
  for (const b of [enable, release]) b.dataset.min = 'm';
  const w = desk.add({ id: 'power', kind: 'card', title: 'Power', sizes: ['s', 'm'], widths: { s: 220, m: 268 },
    head: [word, dots], body: [cells, say, el('div', { class: 'cells three' }, enable, release, stop), status.root] });
  let last = '', locked = null, p0 = null, base = ''; // locked: why Enable waits (paused, no link), null: it does not

  // Enable is the only one a pause or a lost link holds (Release and E-stop are taken while paused: host/gate.py)
  function gate(why) {
    if (locked && !why) status.set('');
    locked = why;
    if (why) status.set(why, 'warn');
    paint();
  }
  function paint() {
    enable.disabled = !p0 || !can(enable.dataset.action, p0) || !!locked;
    enable.title = locked ?? base;
    enable.classList.toggle('primary', !enable.disabled);
  }

  return {
    root: w.root,
    gate,
    // host.power {state, drives, fault, clearable} | undefined (a host without power)
    frame(p) {
      const key = p ? `${p.state}|${p.drives.join()}|${p.fault}|${p.clearable}` : '';
      p0 = p ?? null;
      if (key === last) { paint(); return; }
      last = key;
      status.set(locked ?? '', locked ? 'warn' : ''); // a refusal said why the state then would not take the command: the state moved on
      const v = p ? powerView(p) : { text: '–', tone: '', say: '' };
      word.textContent = v.text;
      word.className = `pword ${v.tone}`;
      word.title = say.textContent = say.title = v.say;
      const drives = p?.drives ?? [];
      cells.replaceChildren(...drives.map((d, i) => el('span', { class: `legcell ${d}`, title: d }, `L${i}`)));
      dots.replaceChildren(...drives.map((d, i) => el('i', { class: d, title: `L${i} ${d}` })));
      const clear = !!p && can('clear', p); // a tripped drive: the first button clears it
      enable.textContent = clear ? 'Clear' : 'Enable';
      enable.dataset.action = clear ? 'clear' : 'enable';
      base = clear ? `clear a stall trip (0x3D): the drive re-enables in ${words.clearWait.toFixed(1)} s`
        : 'zero each drive where it stands, enable it, hold there';
      release.disabled = !p || !can('release', p);
      stop.disabled = !p || !can('stop', p);
      paint();
    },
    failed: (msg) => status.set(msg, 'bad'),
  };
}
