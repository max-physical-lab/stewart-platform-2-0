// The auto modes' windows that are not Balance's (main.js): Return's (card.js) and Rally's (rally.js), each shown in its
// own mode, both fed by the link's hello and frames.
import { returnCard } from './card.js';
import { rallyCard } from './rally.js';

// send(msg): the link's command; desk: the page's windows; v: the viewer.
export function makeAutos(desk, send, v) {
  const ret = returnCard(desk, send, v), rally = rallyCard(desk, send, v);
  return {
    ret,
    rally,
    show(mode) { ret.show(mode === 'return'); rally.show(mode === 'rally'); },
    hello(m) { ret.hello(m); rally.hello(m); },
    frame(f) { ret.frame(f); rally.frame(f); },
  };
}
