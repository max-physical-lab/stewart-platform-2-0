// Ball card (every mode, folds to its title): the simulated world's hand on
// the ball — what a person does on the real machine: choose the ball (a new
// plant), set one down, drop one, flick it, push it, take it away. It is not
// a control mode: the ball rolls on whatever the platform does (play with it
// in Stream or Move); in Balance the host keeps it on the plate. Shown on the
// model and in the camera window (ball.js).
import { button, buttons, el, fold, note, select, shut } from './ui.js';

// sim(action, extra): a simulated-world action (link.js).
export function ballCard(sim) {
  const kind = select('ball', [], '', (k) => sim('kind', { kind: k }));
  const status = note();
  const act = (label, action, title) => Object.assign(button(label, () => { status.set(''); sim(action); }), { title });
  const body = el('div', { class: 'fold' }, el('div', {},
    kind.root,
    buttons(act('Place', 'place', 'set a ball down at the center'),
      act('Drop', 'drop', 'drop one from 30 mm, rolling, near the center')),
    buttons(act('Flick', 'flick', 'kick the ball sideways (400 mm/s)'),
      act('Push', 'push', 'a steady push on the ball for 0.5 s'),
      act('Remove', 'remove', 'take the ball away')),
    status.root));
  const toggle = el('button', { class: 'btn', title: 'collapse / expand' });
  const root = el('section', { class: 'card' }, el('h2', {}, 'Ball', toggle), body);
  fold(toggle, 'stewart.ball', true, (on) => shut(body, !on));
  return {
    root,
    // hello.sim: {balls, kind}; null on a real machine (the ball is put on by hand)
    configure(world) {
      for (const b of body.querySelectorAll('button, select')) b.disabled = !world;
      if (!world) { status.set('a real machine: the ball is put on by hand', 'warn'); return; }
      kind.options(world.balls.map((b) => [b, b]), world.kind);
      kind.set(world.kind);
      status.set('');
    },
    frame(f) { if (f.sim && kind.get() !== f.sim.kind) kind.set(f.sim.kind); }, // chosen on another page
    failed: (msg) => status.set(msg, 'bad'),
  };
}
