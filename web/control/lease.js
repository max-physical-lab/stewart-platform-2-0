// Who drives the machine (host/leasing.py; 12 §3.1): the lease chip in the top bar. Nobody holds it: this page's first
// command takes it (the hub's rule 1), nothing to press. This page holds it: "you drive", and a claim every
// hello.leaseRenewS keeps it while the tab is visible only (a hidden tab lets it lapse: an agent may claim it then).
// Another page holds it: its commands are refused here (status.js LEASED); "Take control" hands it over now (claim.take:
// a person's, U2), in two presses within ARM_MS; once its holder stopped sending (frame lease.ttl 0) one press claims it.
// Arm agents (13 §A5, host/agentarm.py; only on a hub with the gate: hello.agentArm not null): agents may drive the machine for
// ARM_MIN minutes, two presses while the page is visible; the chip counts down (frame.agentArm.left).
import { el } from './ui.js';

export const WHO = 'playground'; // what this page's claims call it (shown to the other pages)
export const ARM_MS = 3000; // a takeover's (and an arming's) second press, within this
export const ARM_MIN = 10; // minutes an arming lets agents drive (the hub takes 1..30)
// frame.agentArm (null: no gate) -> the chip's words for it ('' none)
export const armText = (a) => (a == null ? '' : a.left > 0
  ? `agents armed ${Math.floor(a.left / 60)}:${String(Math.floor(a.left % 60)).padStart(2, '0')}` : 'agents not armed');

// frame {driver, lease: {holder, who, ttl}}, you (hello.you) -> the chip's state: pure
export function leaseView(f, you) {
  const l = f?.lease ?? { holder: f?.driver ?? null, who: null, ttl: null };
  if (l.holder == null) return { text: 'free: your first command takes control', tone: 'cool', mine: false, free: true, canClaim: false, canTake: false, lead: null };
  if (l.holder === you) return { text: 'you drive', tone: 'fine', mine: true, free: false, canClaim: false, canTake: false, lead: null };
  const who = `#${l.holder} ${l.who ?? 'agent'}`, lapsed = l.ttl != null && l.ttl <= 0;
  return { text: lapsed ? `${who}: lapsed` : `${who} drives · ${(l.ttl ?? 0).toFixed(1)} s`, tone: lapsed ? 'cool' : 'hot',
    mine: false, free: false, canClaim: lapsed, canTake: !lapsed, lead: who };
}

// The message the chip's button sends now (null: none): a claim once lapsed, a hand-over (two presses) while live.
export const takeMsg = (v) => (v.canClaim ? { type: 'claim', who: WHO } : v.canTake ? { type: 'claim', action: 'take', who: WHO } : null);

// send(msg), up(): the link's; visible(): whether the page is seen (document.visibilityState); clock(): ms; every: setInterval.
export function makeLease({ send, up = () => true, visible = () => document.visibilityState === 'visible', clock = () => performance.now(),
  every = (fn, ms) => setInterval(fn, ms) }) {
  const word = el('span', { class: 'lword', 'data-verb': 'claim', 'data-widget': 'lease.chip', title: 'who drives the machine' }, '–');
  const take = el('button', { class: 'opt', 'data-verb': 'claim.take', 'data-widget': 'lease.take', hidden: '',
    title: 'take control of the machine from the page that drives it' }, 'Take control');
  const armBtn = el('button', { class: 'opt', 'data-verb': 'agent.arm', 'data-widget': 'agent.arm', hidden: '',
    title: `let agents drive this machine for ${ARM_MIN} minutes (they are refused until you do)` }, 'Arm agents');
  const armWord = el('span', { class: 'lword cool' }, '');
  const root = el('div', { class: 'sec lease' }, el('b', {}, 'DRIVER'), word, take, armWord, armBtn);
  let you = null, renewMs = 1000, view = leaseView(null, null), armed = -Infinity, lastClaim = -Infinity, timer = 0, gate = null, armAt = -Infinity;

  const paint = () => {
    word.textContent = view.text;
    word.className = `lword ${view.tone}`;
    const m = takeMsg(view), arming = m?.action === 'take' && clock() - armed < ARM_MS;
    take.hidden = !m;
    take.textContent = arming ? 'Confirm take' : 'Take control';
    armWord.textContent = armText(gate);
    armBtn.hidden = gate == null;
    armBtn.textContent = clock() - armAt < ARM_MS ? 'Confirm arm' : 'Arm agents';
  };
  armBtn.addEventListener('click', () => {
    if (gate == null || !visible()) return; // a person at a visible page only
    if (clock() - armAt >= ARM_MS) { armAt = clock(); paint(); return; }
    armAt = -Infinity;
    send({ type: 'agent', action: 'arm', minutes: ARM_MIN });
    paint();
  });
  take.addEventListener('click', () => {
    const m = takeMsg(view);
    if (!m) return;
    if (m.action === 'take' && clock() - armed >= ARM_MS) { armed = clock(); paint(); return; } // the next frame paints it back
    armed = -Infinity;
    send(m);
    paint();
  });
  // a claim each renewal while this page drives and is seen (the hub's lease lapses LEASE s after its last command)
  const renew = () => {
    if (view.mine && up() && visible() && clock() - lastClaim >= renewMs) { lastClaim = clock(); send({ type: 'claim', who: WHO }); }
  };

  return {
    root,
    view: () => view,
    hello(m) {
      you = m.you ?? null; renewMs = 1000 * (m.leaseRenewS ?? 1); gate = m.agentArm ?? null; view = leaseView(null, you); paint();
      clearInterval(timer);
      timer = every(renew, Math.min(renewMs, 250)); // a paused session sends no frames: the renewals go on without them
    },
    frame(f) { view = leaseView(f, you); gate = f.agentArm ?? null; paint(); renew(); },
    renew,
  };
}
