// Balance card (Balance mode): the host keeps a ball on the plate (camera →
// filter → balancer, host/modes.py). Nothing here steers the platform. What
// the card offers is the simulated world's side — what a hand does on the
// real machine: put a ball down, drop one, flick it, push it, take it away,
// choose the ball (a new plant). The readout is the panels' (dash.js) and
// the ball and the host's estimate on the model (ball.js).
import { button, buttons, card, el, note, select } from './ui.js';

// sim(action, extra): a simulated-world action (link.js).
export function balanceCard(sim) {
  const kind = select('ball', [], '', (k) => sim('kind', { kind: k }));
  const status = note();
  const act = (label, action, title) => Object.assign(button(label, () => sim(action)), { title });
  return {
    root: card('Balance',
      el('p', { class: 'hint' }, 'the host balances on its own; these are the simulated world’s hand'),
      kind.root,
      buttons(act('Place', 'place', 'set a ball down at the center'),
        act('Drop', 'drop', 'drop one from 30 mm, rolling, near the center')),
      buttons(act('Flick', 'flick', 'kick the ball sideways (400 mm/s)'),
        act('Push', 'push', 'a steady push on the ball for 0.5 s'),
        act('Remove', 'remove', 'take the ball away')),
      status.root),
    // hello.sim: {balls, kind}; null on a real machine (nothing to offer)
    configure(world) {
      for (const b of this.root.querySelectorAll('button, select')) b.disabled = !world;
      if (!world) { status.set('a real machine: put the ball on by hand', 'warn'); return; }
      kind.options(world.balls.map((b) => [b, b]), world.kind);
      kind.set(world.kind);
      status.set('');
    },
    failed: (msg) => status.set(msg, 'bad'),
    cancel: () => status.set(''),
  };
}
