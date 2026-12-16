// The one place a page command becomes a wire message and is sent (Phase 1). A command is a verb row of the host's hello: verbMsg
// (web/control/verbmsg.js) builds it from the row's declared args, bounds and defaults, and `cmd.run` hands it to the send the caller
// was given (the card's own: the link's in web/control/page.js). A row this machine does not have, or a value its bounds refuse, is not sent: it
// is a refusal, shaped as the host's own (`refusalOf`) and handed to the call's `onRefused`, else to the page's refusal sink
// (setRefusalSink, web/control/page.js: refusals.js, the same route as the host's). A call that refuses on purpose says so: `{quiet: reason}` drops
// the refusal only before the verb rows have arrived (the first hello); no sink and no onRefused throws. Nothing else in web/control
// builds a `type`. Each ask is stamped with its sequence (`ask`, a positive int): the host echoes it in its refusal, and a refusal ends only
// the ask it names (web/control/proto/inflight.js refuse), so a late refusal of an older ask ends nothing.
import { haveRows, rowOf, verbMsg } from '../verbmsg.js';
import { inflight } from './inflight.js';
import { askKey, confirmOf, keyOf } from './confirm.js';

const wire = { sink: null }; // the page's refusal path: setRefusalSink sets it (web/control/page.js, once refusals.js exists)
/** The page's refusal sink: fn(refusal). null clears it (tests). */
function setRefusalSink(fn) {
  wire.sink = fn ?? null;
}

/** The message of (type, action) with `values`, built from its row (not sent). */
function build(type, action = null, values = {}) {
  return verbMsg(rowOf(type, action), values);
}

/**
 * A refusal of (type, action) that this page decided before sending (`e`: the RangeError), in the shape the host's refusal takes:
 * {re, action (when the command has one), widget (its verb row's), message}. refusals.js routes it; web/control/link.js uses it for a command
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

// how: a call's `how` is absent, a refusal function, or {quiet: reason}. The reason must say why nothing is shown (a real sentence).
function quietReason(how) {
  if (how == null || typeof how === 'function')
    return null;
  if (typeof how !== 'object' || !('quiet' in how) || typeof how.quiet !== 'string' || how.quiet.trim().length < 20) {
    throw new TypeError('cmd.run: the last argument is a refusal function, or {quiet: reason} (a reason of 20+ characters)');
  }
  return how.quiet;
}

/**
 * Sends the message of (type, action) built from its row. Returns true when sent. `send` is the caller's (the link's send, or a card's
 * injected one) and answers false when it refused the message (down): that is a refusal like a build's. The message is built before anything is sent: a refused value leaves the line alone and is refused (see the header).
 */
// the ask's sequence (`ask` on the wire, a positive int): the host echoes it in a refusal, so a late refusal of an older ask ends nothing
const askSeq = { n: 0 };
/** A Stop (E-stop, Script Stop): its outcome is said by its sticky cue alone, never by a card line (one assertive announcement per outcome). */
export const isStop = (type, action = null) => confirmOf(keyOf(type, action)).stop === true;

function run(send, type, action = null, values = {}, how = null) {
  const quiet = quietReason(how);
  const own = typeof how === 'function' ? how : null;
  let msg;
  try {
    msg = build(type, action, values);
  } catch (e) {
    if (quiet !== null && !haveRows())
      return false; // before the first hello: no row to build from yet (the reason says so)
    const report = own ?? wire.sink;
    if (!report)
      throw e;
    report(refusalOf(type, action, e));
    return false;
  }
  // asking: a command still waiting for its answer is not sent again (inflight.js); a send that throws leaves nothing asking
  const ask = ++askSeq.n;
  if (!inflight.begin(askKey(type, action, values), values, ask))
    return false;
  // one reporter: this call's (its handler, else the page sink); with neither, the link reports it (its onRefused), so it is never dropped
  const reporter = own ?? wire.sink;
  let sent;
  try {
    sent = send({ ...msg, ask }, { report: reporter == null }) !== false;
  } catch (e) {
    inflight.drop(askKey(type, action, values), String(e?.message ?? e));
    throw e;
  }
  if (sent)
    return true;
  // a send answered false (the link is down): nothing is asking; the refusal goes where a build's does; a Stop's cue says why it was not sent
  inflight.drop(askKey(type, action, values), 'link down');
  if (!isStop(type, action))
    reporter?.(refusalOf(type, action, NOT_CONNECTED)); // a Stop's words are its sticky cue (stopcue.js): said once
  return false;
}

/** A read the page sends before the first hello: no verb row exists yet to build it from, and the hello's poll re-reads (quiet until then). */
export const quietBeforeHello = { quiet: 'before the first hello: no verb row exists yet to build from; the hello poll re-reads' };

// the words of a send the link refused here (it is down: nothing is queued)
export const NOT_CONNECTED = 'not connected to the host: not sent';

export const cmd = { build, run, refusalOf, setRefusalSink, NOT_CONNECTED };
