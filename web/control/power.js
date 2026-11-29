// Power (first of the controls, every mode; Stop stays in every size): the machine's power as the host reports it (frame host.power:
// the firmware's state, each drive's, the fault; host/firmware.py) and its commands — Enable, Clear (stall trips), Release,
// E-stop (F7, braked and holding) and, on a machine, Reboot a leg. Which ones may run now is the host's (frame.power_can,
// host/powerrules.py: null = may, else a code whose words are hello.powerWords[code]); the page decides none of it.
// E-stop is never disabled (DV8). Release takes two presses within ARM_MS; while the host's guard holds it (a code of
// hello.powerForceable, host/powerrules.py RELEASE_GUARD: the platform may be tilted or its pose unknown) "Force…" offers a
// forced release: a person's only (U3), behind "my hand is on the plate" and two presses again. While the machine is not on, no mode drives it: the mode pills wait.
import { words } from './hostwords.js';
import { button, checkbox, el, note, tag } from './ui.js';

export const ARM_MS = 3000;

// power {state, drives, fault} -> {text, tone, say}: pure (status.js uses it too).
export function powerView(p) {
  const tripped = p.drives.some((d) => d === 'tripped');
  switch (p.state) {
    case 'booting': return { text: 'booting', tone: 'cool', say: 'configuring the drives, finding where each crank lies' };
    case 'off': return tripped ? { text: 'off', tone: 'hot', say: 'drives disabled; a leg is still tripped: Clear it, then Enable' }
      : { text: 'off', tone: 'cool', say: 'Enable holds the platform here, then pick a mode. Off: it rests where it fell.' };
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

// The Power window (the desk's, a card; it never collapses past its commands: small, the state, a dot per drive and the
// three commands, each whole on one row; medium, a cell per drive and the sentence). send(msg): to the host (link.js);
// clock(): ms, later(fn, ms): setTimeout (the two presses).
export function powerCard(desk, send, { clock = () => performance.now(), later = (fn, ms) => setTimeout(fn, ms) } = {}) {
  const word = el('span', { class: 'pword', 'data-c': 'also' }, '–');
  const dots = el('span', { class: 'legdots', 'data-only': 's', 'data-c': 'also' });
  const cells = el('div', { class: 'cells legs6', 'data-min': 'm' });
  const say = el('p', { class: 'hint', 'data-min': 'm' }, '');
  const status = note();
  const cmd = (action, extra = {}) => { status.set(''); send({ type: 'power', action, ...extra }); };
  const enable = tag(button('Enable', () => cmd('enable')), 'power.enable', 'power.enable');
  const clear = tag(button('Clear', () => cmd('clear')), 'power.clear', 'power.clear');
  const release = tag(button('Release', () => twice('release', () => cmd('release'))), 'power.release', 'power.release');
  const stop = tag(button('E-stop', () => cmd('stop')), 'power.stop', 'power.stop');
  stop.title = 'brake and hold: every drive brakes to rest (F7) and holds';
  stop.classList.add('danger');
  // the forced release (U3): a person's, behind the hand on the plate; its row shows only while the guard holds Release
  const hand = checkbox('my hand is on the plate', false, () => paint());
  const forceBtn = button('Force release', () => twice('force', () => cmd('release', { force: true, hand_on_plate: true })));
  forceBtn.classList.add('danger');
  const forceRow = el('div', { class: 'force', hidden: '' }, hand.root, forceBtn);
  const forceLink = el('button', { class: 'x', title: 'release although the host guards it (your hand on the plate)',
    onclick: () => { forceRow.hidden = !forceRow.hidden; paint(); } }, 'Force…');
  const reboot = tag(el('div', { class: 'cells reboot', hidden: '' }), 'power.reboot', 'power.reboot');
  // Enable held for want of a reference (host/lastpose.py: no last_q): the operator looks at the machine and confirms it stands where the
  // page draws it (no leg a whole turn off); the host takes its reads as the truth (calrun.zero.apply source landing: nothing moves)
  const landBtn = button('Confirm landing', () => twice('land', () => { status.set(''); landRow.hidden = true;
    send({ type: 'calrun', action: 'zero.apply', source: 'landing', legs: 'all' }); }));
  landBtn.classList.add('primary');
  const landRow = el('div', { class: 'landing', hidden: '' }, el('p', { class: 'hint' },
    'The host has no record of where the cranks last were. Look at the machine: if every leg is where the page draws it, confirm.'), landBtn);
  const w = desk.add({ id: 'power', kind: 'card', title: 'Power', sizes: ['s', 'm'], widths: { s: 220, m: 268 }, pinned: true, // the page's one E-stop: never off the desk
    head: [word, dots], body: [cells, say, el('div', { class: 'cells three' }, enable, clear, release, stop), forceLink, forceRow, reboot, landRow, status.root] });
  let last = '', why = null, held = null, p0 = null, can = null, armed = { at: -Infinity, what: null }, wordsOf = {}, legs = false;
  let forceable = new Set(); // the release codes a person may force (hello.powerForceable: the host's release guard)
  const twice = (what, go) => { // the first press arms, a second within ARM_MS sends
    if (armed.what === what && clock() - armed.at < ARM_MS) { armed = { at: -Infinity, what: null }; go(); paint(); return; }
    armed = { at: clock(), what };
    paint();
    later(paint, ARM_MS);
  };
  const live = (what) => armed.what === what && clock() - armed.at < ARM_MS;
  const no = (action) => (can ? can[action] : 'no_report'); // null: may
  const sayNo = (code) => (code == null ? null : wordsOf[code] ?? (code === 'no_report' ? 'no frame from the host yet' : code));

  function paint() {
    const clearing = !!can && can.clear === null; // a tripped drive the host would clear: Clear in Enable's place
    enable.hidden = clearing;
    clear.hidden = !clearing;
    enable.disabled = no('enable') !== null || !!why;
    enable.title = why ?? sayNo(no('enable')) ?? 'zero each drive where it stands, enable it, hold there';
    enable.classList.toggle('primary', !enable.disabled);
    clear.disabled = !!why;
    clear.title = why ?? `clear a stall trip (0x3D): the drive re-enables in ${words.clearWait.toFixed(1)} s`;
    release.disabled = no('release') !== null || !!held;
    release.textContent = live('release') ? 'Confirm release' : 'Release';
    release.title = held ?? sayNo(no('release')) ?? 'disable the drives at rest: the platform falls onto its stops';
    const guarded = forceable.has(no('release')) && !held;
    forceLink.hidden = !guarded;
    if (!guarded) forceRow.hidden = true;
    forceBtn.disabled = !hand.get();
    forceBtn.textContent = live('force') ? 'Confirm force' : 'Force release';
    landBtn.textContent = live('land') ? 'Yes: it stands as drawn' : 'Confirm landing';
    landBtn.disabled = !!why;
    const r = can?.reboot;
    reboot.hidden = !legs || !r || typeof r !== 'object';
    if (!reboot.hidden) {
      reboot.replaceChildren(...r.legs.map((i) => Object.assign(button(`Reboot L${i}`, () => cmd('reboot', { leg: i })),
        { disabled: !!why, title: why ?? `boot leg ${i}'s drive again (its crank angle unknown, its drive off)` })));
    }
  }

  return {
    root: w.root,
    // why: what holds Enable, Clear and Reboot (no link, paused, another page drives); held: what holds Release (it is
    // taken paused: no link, another page drives). E-stop: nothing.
    gate(w_, held_ = null) {
      if (why && !w_) status.set('');
      why = w_ ?? null; held = held_;
      if (why) status.set(why, 'warn');
      paint();
    },
    hello(m) { wordsOf = m.powerWords ?? {}; forceable = new Set(m.powerForceable ?? []); legs = (m.verbs ?? []).some((v) => v.type === 'power' && v.action === 'reboot'); paint(); },
    // host.power {state, drives, fault} | undefined (a host without power); can: frame.power_can
    frame(p, can_) {
      can = can_ ?? null;
      const key = p ? `${p.state}|${p.drives.join()}|${p.fault}|${JSON.stringify(can)}` : '';
      p0 = p ?? null;
      if (key === last) { paint(); return; }
      last = key;
      status.set(why ?? '', why ? 'warn' : ''); // a refusal said why the state then would not take the command: the state moved on
      const v = p0 ? powerView(p0) : { text: '–', tone: '', say: '' };
      word.textContent = v.text;
      word.className = `pword ${v.tone}`;
      word.title = say.textContent = say.title = v.say;
      const drives = p0?.drives ?? [];
      cells.replaceChildren(...drives.map((d, i) => el('span', { class: `legcell ${d}`, title: d }, `L${i}`)));
      dots.replaceChildren(...drives.map((d, i) => el('i', { class: d, title: `L${i} ${d}` })));
      paint();
    },
    failed: (msg) => { status.set(msg, 'bad'); if (/no last_q/.test(msg)) { landRow.hidden = false; paint(); } },
  };
}
