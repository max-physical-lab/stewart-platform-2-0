// Who drives the machine (host/session/leasing.py): the lease chip in the top bar. Nobody holds it: this page's first
// command takes it (the hub's rule 1), nothing to press. This page holds it: "you", and a claim every
// hello.leaseRenewS keeps it while the tab is visible only (a hidden tab lets it lapse: an agent may claim it then).
// Another page holds it: its commands are refused here (gate/gate.js LEASED); "Take control" hands it over now (claim.take:
// a person's), in two presses within ARM_MS; once its holder stopped sending (frame lease.ttl 0) one press claims it.
// A job or a window holds the bench (frame lease.held): it has the machine whoever leads, nobody between two of its commands, and the hub
// refuses all of this page but a Stop and the two presses.
// An agent drives under the same lease (no arming: the user is told aloud, user 11-30).
import { policy } from 'hwc/control/policy.js';
import { ARM_MS, arming, busyAnnounce, button, el, tag } from 'hwc/control/ui.js';
import { cmd } from './proto/cmd.js';
import { endWord, inflight } from './proto/inflight.js';
import { stateWord } from 'hwc/control/notice/index.js';

export const WHO = 'playground'; // what this page's claims call it (shown to the other pages)
export { ARM_MS }; // a takeover's second press, within this (ui.js)

const PLAIN = Object.freeze({ [WHO]: 'another page' }); // a holder by the name it claims with; any other is a program

// frame {driver, lease: {holder, who, ttl, held}}, you (hello.you) -> the chip's state: pure
export function leaseView(f, you) {
  const l = f?.lease ?? { holder: f?.driver ?? null, who: null, ttl: null };
  if (l.held) // never this page's: its connection names no hold
    return { text: 'an agent', tone: 'hot', mine: false, free: false, canClaim: false, canTake: true, lead: 'a hold on the bench' };
  if (l.holder == null)
    return { text: 'nobody', tone: 'cool', mine: false, free: true, canClaim: false, canTake: false, lead: null };
  if (l.holder === you)
    return { text: 'you', tone: 'fine', mine: true, free: false, canClaim: false, canTake: false, lead: null };
  const who = `#${l.holder} ${l.who ?? 'agent'}`, lapsed = l.ttl != null && l.ttl <= 0;
  return { text: lapsed ? 'nobody' : PLAIN[l.who] ?? 'an agent', tone: lapsed ? 'cool' : 'hot',
    mine: false, free: false, canClaim: lapsed, canTake: !lapsed, lead: who };
}

// The message the chip's button sends now (null: none): a claim once lapsed, a hand-over (two presses) while live.
export const takeMsg = (v) => (v.canClaim ? cmd.build('claim', null, { who: WHO }) : v.canTake ? cmd.build('claim', 'take', { who: WHO }) : null);

// send(msg), up(): the link's; visible(): whether the page is seen (document.visibilityState); clock(): ms; every: setInterval.
export function makeLease({ send, up = () => true, visible = () => document.visibilityState === 'visible', clock = () => performance.now(),
  every = policy.every, later = policy.after, refused = null }) { // refused(r): a renewal the page cannot build (refusals.js routes it)
  const word = el('span', { class: 'lword', 'data-verb': 'claim', 'data-widget': 'lease.chip', title: 'who drives the machine' }, '–');
  const take = tag(button('Take control', () => {
    const m = takeMsg(view);
    if (!m)
      return;
    if (m.action === 'take' && !arm.press('take')) {
      paint();
      later(paint, policy.notice.arm);
      return;
    } // the first press arms; its label reverts at ARM_MS (one shot)
    arm.disarm();
    cmd.run(send, 'claim', m.action ?? null, { who: WHO, you }, refused); // you: the page's id, which the lease frame names its holder by // the send begins the wait (inflight: a frame that shows this page holding it, a refusal, or the lapse)
    paint();
  }, { shape: 'pill', title: 'Take control of the machine', attrs: { hidden: '' } }), 'claim.take', 'lease.take');
  const root = el('div', { class: 'sec lease' }, el('b', {}, 'DRIVER'), word, take);
  // renewMs is 1000 until the hello sets it; renew() does nothing before a hello (`you` is null, so view.mine is false): the 1000 is never used
  let you = null, renewMs = policy.lease.renew, view = leaseView(null, null), lastClaim = -Infinity, timer = 0;
  let takeKey = 'claim.take'; // the command the take's busy asks (its end's words)
  const arm = arming(clock); // a hand-over's two presses (ui.js)

  const paint = () => {
    stateWord(word, view.text);
    word.className = `lword ${view.tone}`;
    const m = takeMsg(view), confirming = m?.action === 'take' && arm.live('take');
    take.hidden = !m;
    // a take asks (or a claim of a lapsed lease, while this page does not hold it yet): busy; else the label (not locked)
    const askKey = inflight.asking('claim.take') ? 'claim.take' : inflight.asking('claim') && !view.mine ? 'claim' : null;
    if (askKey) {
      takeKey = askKey;
      busyAnnounce(take, 'Taking…', 'Take control');
    }
    else {
      busyAnnounce(take, null, 'Take control', endWord(takeKey));
      take.textContent = confirming ? 'Sure?' : 'Take control';
    }
  };
  inflight.on((key) => {
    if (key === 'claim.take' || key === 'claim')
    paint();
  }); // the press, the frame that shows it, a refusal, a lapse
  // a claim each renewal while this page drives and is seen (the hub's lease lapses LEASE s after its last command)
  const renew = () => {
    if (view.mine && up() && visible() && clock() - lastClaim >= renewMs) {
      lastClaim = clock();
      cmd.run(send, 'claim', null, { who: WHO }, refused);
    }
  };

  return {
    root,
    view: () => view,
    hello(m) {
      you = m.you ?? null;
      renewMs = 1000 * (m.leaseRenewS ?? policy.lease.renewDefaultS);
      view = leaseView(null, you);
      paint();
      policy.clear(timer);
      // a paused session sends no frames: the renewals go on without them (each renewal checks its own gap). The tick is a quarter of the
      // interval, so a renewal due between two ticks is at most a quarter late (a tick at the interval could land just before the due time
      // and wait a whole interval more)
      timer = every(renew, renewMs / policy.lease.ticksPerRenewal);
    },
    // the line went away: the holder the last session named is not this session's, and no renewal may claim on it before the next hello (#245)
    forget() {
      you = null;
      view = leaseView(null, null);
      policy.clear(timer);
      paint();
    },
    frame(f) {
      view = leaseView(f, you);
      paint();
      renew();
    },
    renew,
  };
}
