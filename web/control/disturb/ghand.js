// The gesture's sends and their refusals: the counter is this module's own state. hand(make) builds a host command and sends it
// through ctx.send; a refusal (a value the row refuses, or the link is down) counts in refused() and goes to ctx.failed(msg), the
// card's refusal, not a throw out of the press. gesture.js reads refused() to tell whether a release's own sends were refused.
import { sendBuilt } from './gmodel.js';

export function makeHand(ctx) {
  let refusals = 0;
  const hand = (make) => sendBuilt(make, ctx.send, (msg) => {
    refusals++;
    ctx.failed(msg);
  });
  return { hand, refused: () => refusals };
}
