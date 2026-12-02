// Size: 165 lines, over the 150 target (Phase 9 checked, kept whole): powerCard is one card; every command's lock reads the host's power frame
// (last, why, held, p0, can, wordsOf, legs). powerView, the pure part, sits above it.
// Power (first of the controls, every mode; Stop stays in every size): the machine's power as the host reports it (frame host.power:
// the firmware's state, each drive's, the fault; firmware/g474/core) and its commands — Enable, Clear (stall trips), Release,
// E-stop (F7, braked and holding) and, on a machine, Reboot a leg. Which ones may run now is the host's (frame.power_can,
// host/safety/powerrules.py: null = may, else a code whose words are hello.powerWords[code]); the page decides none of it.
// E-stop is never disabled (DV8). Its wording, corrected: refused locally when the page knows the link is down (cmd.run: "not connected to the host: not sent", nothing queued); otherwise sent; a frame that shows the drives stopped confirms it (inflight), and when no frame or reply shows it within the ask wait (policy.inflight.ask, 2 s) the cue "sent — no answer from the host" is said in its own assertive node. Release takes two presses within ARM_MS (no pose guard: 2.0's gearbox holds a released plate by its
// friction, host/safety/powerrules.py). While the machine is not on, no mode drives it: the mode pills wait.
import { policy } from './policy.js';
import { show } from 'hwc/ui/format.js';
import { words } from './hostwords.js';
import { ARM_MS, arming, busyAnnounce, button, el, lockNode, retitle, tag } from './ui.js';
import { inlineNote, notice, reasonLine, stateWord } from './notice/index.js';
import { has } from './verbmsg.js';
import { cmd } from './proto/cmd.js';
import { bindLock } from './gate/bind.js';
import { openGate } from './gate/gate.js';
import { endWord, inflight } from './proto/inflight.js';
import { askKey } from './proto/confirm.js';
import { stopCues } from './stopcue.js';

export { ARM_MS };
// the reason a lock shows when the host gave none (a host word that is empty, or a code it has no word for)
const NO_REASON = 'not available now';

// power {state, drives, fault} -> {text, tone, say}: pure (status.js uses it too).
export function powerView(p) {
  const tripped = p.drives.some((d) => d === 'tripped');
  switch (p.state) {
    case 'booting': return { text: 'booting', tone: 'cool', say: 'configuring the drives, finding where each crank lies' };
    case 'off': return tripped ? { text: 'off', tone: 'hot', say: 'drives disabled; a leg is still tripped: Clear it, then Enable' }
      : { text: 'off', tone: 'cool', say: 'Enable holds the platform here, then pick a mode. Off: it rests where it fell.' };
    case 'enabling': return { text: 'enabling', tone: 'hot', say: 'each drive: zero here, enable, hold here' };
    case 'on': return { text: 'on', tone: 'fine', say: `the host drives it: ${show(words.f5Hz)} Hz crank angles` };
    case 'stopped': return { text: 'stopped', tone: 'hot',
      say: 'braked and holding (F7). Enable resumes from here; Release lets it down' };
    case 'clearing': return { text: 'clearing', tone: 'hot',
      say: `the tripped drive re-enables itself ${show(words.clearWait, 1)} s after 0x3D, then is zeroed where it stands (or disabled again, from off)` };
    case 'fault': return { text: 'fault', tone: 'alarm',
      say: `${p.fault ?? 'fault'}; the other legs hold. Clear a stall trip, or Release (then Enable)` };
    default: return { text: p.state, tone: 'alarm', say: 'unknown state' };
  }
}

// The Power window (the desk's, a card; it never collapses past its commands: small, the state, a dot per drive and the
// three commands, each whole on one row; medium, a cell per drive and the sentence). send(msg): to the host (link.js);
// clock(): ms, later(fn, ms): setTimeout (the two presses).
export function powerCard(desk, send, { clock = () => performance.now(), later = policy.after, gate = openGate() } = {}) {
  const word = el('span', { class: 'pword', 'data-c': 'also' }, '–');
  const dots = el('span', { class: 'legdots', 'data-only': 's', 'data-c': 'also' });
  const cells = el('div', { class: 'cells legs6', 'data-min': 'm' });
  const say = el('p', { class: 'hint', 'data-min': 'm' }, '');
  const status = inlineNote(); // the last command's words: a refusal (the gate's reason has its own line: lockLine)
  const lockLine = reasonLine(); // the card's one reason line (form 5)
  // the cue area: every unanswered Stop (stopcue.js: E-stop, Script Stop, …) is said here, in this card, whatever mode the page is in;
  // its own assertive node (role=alert), not the polite status line; held (sticky) until its answer
  const stopCue = notice({ level: 'assertive', className: 'note warn' });
  const showCues = (texts) => { if (texts.length) stopCue.show(texts.join(' · '), { sticky: true }); else stopCue.clear(); };
  stopCues.on(showCues);
  showCues(stopCues.list());
  // a refusal of an action (the link down: cmd.run's NOT_CONNECTED included) is the status line's alert (role=alert)
  const act = (action, extra = {}) => { status.set(''); cmd.run(send, 'power', action, extra, (r) => status.set(r.message, 'bad')); };
  const enable = tag(button('Enable', () => act('enable'), { title: 'zero each drive where it stands, enable it, hold there' }), 'power.enable', 'power.enable');
  const clear = tag(button('Clear', () => act('clear')), 'power.clear', 'power.clear');
  const release = tag(button('Release', () => { if (!inflight.asking('power.release')) twice('release', () => act('release')); }, // a press while it asks is no press (no arming)
    { title: 'disable the drives at rest: the gearbox holds the plate (or it sinks a little)' }), 'power.release', 'power.release');
  const stop = tag(button('E-stop', () => act('stop'), { variant: 'danger', title: 'brake and hold: every drive brakes to rest (F7) and holds' }),
    'power.stop', 'power.stop'); // never disabled (DV8, see the header)
  const reboot = tag(el('div', { class: 'cells reboot', hidden: '' }), 'power.reboot', 'power.reboot');
  let legKey = '', legBtns = new Map(); // the reboot buttons, kept while the legs stay the same: the one pressed is the one that shows busy
  // Enable held for want of a reference (host/safety/lastpose.py: no last_q): the operator looks at the machine and confirms it stands where the
  // page draws it (no leg a whole turn off); the host takes its reads as the truth (calrun.zero.apply source landing: nothing moves)
  const landBtn = bindLock(button('Confirm landing', () => twice('land', () => { status.set(''); landRow.hidden = true;
    cmd.run(send, 'calrun', 'zero.apply', { source: 'landing', legs: 'all' }, (r) => status.set(r.message, 'bad')); }), { variant: 'primary' }), gate, 'calrun.zero.apply');
  const landRow = el('div', { class: 'landing', hidden: '' }, el('p', { class: 'hint' },
    'The host has no record of where the cranks last were. Look at the machine: if every leg is where the page draws it, confirm.'), landBtn);
  const w = desk.add({ id: 'power', kind: 'card', title: 'Power', sizes: ['s', 'm'], widths: { s: 220, m: 268 }, pinned: true, // the page's one E-stop: never off the desk
    head: [word, dots], body: [cells, say, el('div', { class: 'cells three' }, enable, clear, release, stop), reboot, landRow, lockLine.root, stopCue.root, status.root] });
  let last = '', why = null, held = null, p0 = null, can = null, wordsOf = {}, legs = false;
  const arm = arming(clock);
  const twice = (what, go) => { // the first press arms, a second within ARM_MS sends
    if (arm.press(what)) { go(); paint(); return; }
    paint();
    later(paint, policy.notice.arm);
  };
  const live = (what) => arm.live(what);
  // the node says busyText while its command asks (inflight), else its label
  const busyOr = (node, key, busyText, label, name) => { if (inflight.asking(key)) busyAnnounce(node, busyText, name); else { busyAnnounce(node, null, name, endWord(key)); node.textContent = label; } };
  const no = (action) => (can ? can[action] : 'no_report'); // null: may
  const sayNo = (code) => (code == null ? null : wordsOf[code] ?? (code === 'no_report' ? 'no frame from the host yet' : code));

  function paint() {
    const clearing = !!can && can.clear === null; // a tripped drive the host would clear: Clear in Enable's place
    enable.hidden = clearing;
    clear.hidden = !clearing;
    // a lock's reason is the title shown while it holds (the host's words); unlocked, the control's own title comes back
    const enBlock = no('enable') !== null || !!why;
    lockNode(enable, enBlock ? (why || sayNo(no('enable')) || NO_REASON) : null);
    enable.classList.toggle('primary', !enBlock);
    busyOr(enable, 'power.enable', 'enabling…', 'Enable', 'Enable');
    retitle(clear, `clear a stall trip (0x3D): the drive re-enables in ${show(words.clearWait, 1)} s`);
    lockNode(clear, why || null);
    const relBlock = no('release') !== null || !!held;
    lockNode(release, relBlock ? (held || sayNo(no('release')) || NO_REASON) : null);
    busyOr(release, 'power.release', 'releasing…', live('release') ? 'Confirm release' : 'Release', 'Release');
    landBtn.textContent = live('land') ? 'Yes: it stands as drawn' : 'Confirm landing';
    const r = can?.reboot;
    reboot.hidden = !legs || !r || typeof r !== 'object';
    if (!reboot.hidden) {
      const key = r.legs.join();
      if (key !== legKey) { // the legs changed: a leg still listed keeps its button (its focus, its busy wait); a new one is made; a gone one leaves
        legKey = key;
        const next = new Map(r.legs.map((i) => [i, legBtns.get(i) ?? button(`Reboot L${i}`, () => act('reboot', { leg: i }), { title: `boot leg ${i}'s drive again (its crank angle unknown, its drive off)` })]));
        for (const [i, b] of legBtns) if (!next.has(i)) b.remove();
        legBtns = next;
        const nodes = [...next.values()];
        for (let k = nodes.length - 1, ref = null; k >= 0; k--) { // in leg order, each before the one after it (only where it is not yet)
          if (nodes[k].parentNode !== reboot || nodes[k].nextSibling !== ref) reboot.insertBefore(nodes[k], ref);
          ref = nodes[k];
        }
      }
      for (const [i, b] of legBtns) { // each leg's ask is its own: two legs can be rebooting at once, each busy and said on its own
        const k = askKey('power', 'reboot', { leg: i });
        if (inflight.asking(k)) busyAnnounce(b, 'rebooting…', `Reboot L${i}`); else { busyAnnounce(b, null, `Reboot L${i}`, endWord(k)); b.textContent = `Reboot L${i}`; }
        lockNode(b, why || null);
      }
    }
  }

  // the host's answer (or its refusal, or the lapse) ends a press's busy: the store says so, and the card repaints
  inflight.on((key, c) => {
    if (key.startsWith('power.')) paint(); // (the unanswered Stop cues are the stop store's: stopcue.js, said in the cue area below)
  });

  return {
    root: w.root,
    // why: what holds Enable, Clear and Reboot (no link, paused, another page drives); held: what holds Release (it is
    // taken paused: no link, another page drives). E-stop is never disabled (DV8).
    gate(w_, held_ = null) {
      why = w_ ?? null; held = held_;
      lockLine.set(why); // its own line: a refusal in status is not overwritten
      paint();
    },
    hello(m) { wordsOf = m.powerWords ?? {}; legs = !!has(m, 'power', 'reboot'); paint(); },
    // host.power {state, drives, fault} | undefined (a host without power); can: frame.power_can
    frame(p, can_) {
      can = can_ ?? null;
      const key = p ? `${p.state}|${p.drives.join()}|${p.fault}|${JSON.stringify(can)}` : '';
      p0 = p ?? null;
      if (key === last) { paint(); return; }
      last = key;
      status.set(''); // the state moved on: a refusal said why the state would not take the command is no longer the news
      const v = p0 ? powerView(p0) : { text: '–', tone: '', say: '' };
      stateWord(word, v.text);
      word.className = `pword ${v.tone}`;
      word.title = say.title = v.say; stateWord(say, v.say);
      const drives = p0?.drives ?? [];
      cells.replaceChildren(...drives.map((d, i) => el('span', { class: `legcell ${d}`, title: d }, `L${i}`)));
      dots.replaceChildren(...drives.map((d, i) => el('i', { class: d, title: `L${i} ${d}` })));
      paint();
    },
    status, // the window's one status line (window/defineWindow.js)
    failed: (msg) => { status.set(msg, 'bad'); if (/no last_q/.test(msg)) { landRow.hidden = false; paint(); } },
  };
}
