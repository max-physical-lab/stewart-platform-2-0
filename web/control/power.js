// Size: 145 lines, under the 150 target: powerCard is one card whose commands read the host's power frame (last, why, held, p0, can,
// wordsOf, legs). The Reboot row (power/reboot.js), the motor switch (power/motor.js) and the landing confirmation (power/landing.js) are their own modules; they take the
// card's sender, gate and two-press arming as parameters. powerView, the pure part, is web/control/power/view.js.
// Power (first of the controls, every mode; Stop stays in every size): the machine's power as the host reports it (frame host.power:
// the firmware's state, each drive's, the fault; firmware/g474/core) and its commands — Enable, Clear (stall trips), Release, Park (the host's
// certified move to its park pose, then release: host/served/realpark.py; on a rig whose hello has the verb),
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
import { openGate } from './gate/gate.js';
import { bindLock } from './gate/bind.js';
import { endWord, inflight } from './proto/inflight.js';
import { stopCues } from './stopcue.js';
import { makeReboot } from './power/reboot.js';
import { makeMotor } from './power/motor.js';
import { makeLanding } from './power/landing.js';
import { powerView } from './power/view.js';

export { ARM_MS };
// the reason a lock shows when the host gave none (a host word that is empty, or a code it has no word for)
const NO_REASON = 'not available now';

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
  const park = bindLock(tag(button('Park', () => { status.set(''); cmd.run(send, 'park', null, {}, (r) => status.set(r.message, 'bad')); },
    { title: 'move to the park pose, then disable the drives' }), 'park', 'power.park'), gate, 'park'); // a move: the gate's reasons (power on, lease, pause; absent: hidden)
  const stop = tag(button('E-stop', () => act('stop'), { variant: 'danger', title: 'brake and hold: every drive brakes to rest (F7) and holds' }),
    'power.stop', 'power.stop'); // never disabled (DV8, see the header)
  const motor = makeMotor({ act, twice: (what, go) => twice(what, go), live: (what) => arm.live(what), busy: (...a) => busyOr(...a) }); // the motor supply's switch: power/motor.js
  const reboot = tag(el('div', { class: 'cells reboot', hidden: '' }), 'power.reboot', 'power.reboot');
  const rebootRow = makeReboot({ cell: reboot, act }); // the Reboot row: power/reboot.js
  // the landing confirmation (Enable held while a leg may be a whole turn off: power_can.enable turn_doubt): power/landing.js
  const landing = makeLanding({ send, gate, status, twice: (what, go) => twice(what, go) });
  const w = desk.add({ id: 'power', kind: 'card', title: 'Power', sizes: ['s', 'm'], widths: { s: 220, m: 268 }, pinned: true, // the page's one E-stop: never off the desk
    head: [word, dots], body: [cells, say, el('div', { class: 'cells three' }, enable, clear, release, stop), park, motor.node, reboot, landing.row, lockLine.root, stopCue.root, status.root] });
  let last = '', why = null, held = null, p0 = null, can = null, wordsOf = {}, legs = false, switches = false;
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
  // the host's words for a whole turn in doubt (host.power.held: which legs, how far; its code's own words when a frame carries none), else null
  const turnDoubt = () => (no('enable') === 'turn_doubt' ? (p0?.held || sayNo('turn_doubt')) : null);
  // the legs in doubt as data (host.power.doubted, #392): what "Let the IMU choose" asks about, with the hold; none otherwise
  const doubtedLegs = () => (no('enable') === 'turn_doubt' && Array.isArray(p0?.doubted) ? p0.doubted : []);

  // the state as the card shows it: the word, its say-line, a cell and a dot per drive (none without a state: p null)
  function showState(p) {
    const v = p ? powerView(p) : { text: '–', tone: '', say: '' };
    stateWord(word, v.text);
    word.className = `pword ${v.tone}`;
    word.title = say.title = v.say; stateWord(say, v.say);
    const drives = p?.drives ?? [];
    cells.replaceChildren(...drives.map((d, i) => el('span', { class: `legcell ${d}`, title: d }, `L${i}`)));
    dots.replaceChildren(...drives.map((d, i) => el('i', { class: d, title: `L${i} ${d}` })));
  }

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
    busyOr(park, 'park', 'parking…', 'Park', 'Park');
    landing.show(turnDoubt(), doubtedLegs());
    landing.btn.textContent = live('land') ? 'Yes: it stands as drawn' : 'Confirm landing';
    landing.imu.textContent = live('imu') ? 'Yes: the IMU\'s turns' : 'Let the IMU choose';
    motor.paint(p0, switches, why);
    rebootRow.paint(can?.reboot, legs, why);
  }

  // the host's answer (or its refusal, or the lapse) ends a press's busy: the store says so, and the card repaints
  inflight.on((key, c) => {
    if (key.startsWith('power.') || key === 'park') paint(); // (the unanswered Stop cues are the stop store's: stopcue.js, said in the cue area below)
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
    hello(m) { wordsOf = m.powerWords ?? {}; legs = !!has(m, 'power', 'reboot'); switches = !!has(m, 'power', 'motor'); paint(); },
    // the host went away or a new session said hello: the state shown is the last session's, so it goes until a frame says it (#245)
    forget() { last = ''; p0 = null; can = null; status.set(''); showState(null); paint(); },
    // host.power {state, drives, fault, held} | undefined (a host without power); can: frame.power_can
    frame(p, can_) {
      can = can_ ?? null;
      const key = p ? `${p.state}|${p.drives.join()}|${p.fault}|${p.motor}|${JSON.stringify(can)}` : '';
      p0 = p ?? null;
      if (key === last) { paint(); return; }
      last = key;
      status.set(''); // the state moved on: a refusal said why the state would not take the command is no longer the news
      showState(p0);
      paint();
    },
    status, // the window's one status line (window/defineWindow.js)
    failed: (msg) => status.set(msg, 'bad'),
  };
}
