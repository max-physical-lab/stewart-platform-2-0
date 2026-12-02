// The one place a page command becomes a wire message and is sent (Phase 1). A command is a verb row of the host's hello: verbMsg
// (web/control/verbmsg.js) builds it from the row's declared args, bounds and defaults, and `cmd.run` hands it to the send the caller
// was given (the card's own: the link's in main.js). A row this machine does not have, or a value its bounds refuse, is not sent: it
// is a refusal, shaped as the host's own (`refusalOf`) and handed to `onRefused`, so it lands where the host's would (refusals.js). With
// no `onRefused`, the error is thrown. Nothing else in web/control builds a `type`.
import { rowOf, verbMsg } from '../verbmsg.js';

/** The message of (type, action) with `values`, built from its row (not sent). */
function build(type, action = null, values = {}) {
  return verbMsg(rowOf(type, action), values);
}

/**
 * A refusal of (type, action) that this page decided before sending (`e`: the RangeError), in the shape the host's refusal takes:
 * {re, action (when the command has one), widget (its verb row's), message}. refusals.js routes it; link.js uses it for a command
 * refused while down.
 */
function refusalOf(type, action, e) {
  const widget = rowOf(type, action ?? null)?.widget;
  return {
    re: type,
    ...(action != null ? { action } : {}),
    ...(widget ? { widget } : {}),
    message: String(e?.message ?? e),
  };
}

/**
 * Sends the message of (type, action) built from its row. Returns true when sent. `send` is the caller's (the link's send, or a card's
 * injected one). The message is built before anything is sent: a refused value leaves the line alone and goes to `onRefused`.
 */
function run(send, type, action = null, values = {}, onRefused = null) {
  let msg;
  try { msg = build(type, action, values); } catch (e) {
    if (!onRefused) throw e;
    onRefused(refusalOf(type, action, e));
    return false;
  }
  send(msg);
  return true;
}

export const cmd = { build, run, refusalOf };
