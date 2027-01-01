// The compile loop of the routines page: an edit of the form is compiled once the hands rest (policy.routines.compileDebounce), each ask carries a
// sequence (`req`) and only the answer of the newest is shown. The host compiles in a thread of its own (host/served/realroutines.py): a newer ask
// replaces one under way (the older is answered `superseded`), a compile a Stop passed is answered `interrupted` (asked again here, once per edit),
// a refused one is an answer with its reason (`ok: false`): the parameters are the page's to fix, not a refusal of the command.
// The state is what the page draws: phase waiting (an edit not sent yet) | compiling | ready | failed | idle, the progress words, the answer.
// `shown` is the compiled routine the page may save: the answer of the newest ask, and only while no later edit has been made.
import { cmd } from 'hwc/control/proto/cmd.js';
import { inflight } from 'hwc/control/proto/inflight.js';
import { log } from 'hwc/control/plain.js';
import { policy } from 'hwc/control/policy.js';

// the verb each reply action answers (its ask ends, web/control/proto/inflight.js reply); `superseded` answers an ask that has been replaced: it ends nothing
const VERB = { compiled: 'compile', interrupted: 'compile', got: 'get', saved: 'save', deleted: 'delete' };

/** @param {{send: Function, refused: (r: any) => void, changed: () => void, after?: Function, clear?: Function}} o */
export function makePlan({ send, refused, changed, after = policy.after, clear = policy.clear }) {
  let seq = 0, timer = 0, want = null, asked = null, retried = false; // want: the form's now; asked: what the newest ask was sent with
  const state = { phase: 'idle', fraction: null, error: '', shown: null };
  const set = (patch) => {
    Object.assign(state, patch);
    changed();
  };
  // the host's own reason names its fields and its errors: the console keeps it
  const failed = (m, text = 'Not possible: change a value') => {
    log(`routines ${m.action}`, m.error);
    set({ phase: 'failed', error: text, shown: null });
  };
  // the ask's wait lapsed with no word (policy.inflight.compile; each word of progress restarts it: inflight.stir): the form says so (a wait that ends in a reply is `compiled` or `superseded` above)
  inflight.on(() => {
    if (state.phase === 'compiling' && inflight.get('routines.compile')?.state === 'timeout')
    set({ phase: 'failed', error: 'No answer: compile again', shown: null });
  });

  function fire() {
    timer = 0;
    if (!want)
      return;
    const req = ++seq;
    asked = want;
    // a compile that cannot be sent (the link is down, a bound refused) is the page's refusal: the line says why, and the old answer is no longer the form's
    if (!cmd.run(send, 'routines', 'compile', { gen: want.gen, params: want.params, req }, (r) => {
      refused(r);
      set({ phase: 'failed', error: r.message, shown: null });
    }))
      return;
    set({ phase: 'compiling', fraction: null, error: '' });
  }

  return {
    state,
    /** the form changed (or a generator was chosen): compile it once the hands rest. @param {string} gen @param {Record<string, any>} params */
    edit(gen, params) {
      want = { gen, params };
      retried = false;
      clear(timer);
      timer = after(fire, policy.routines.compileDebounce);
      set({ phase: 'waiting', shown: null, error: '' }); // (what was compiled is not the form's any more: not saved, not run)
    },
    /** a `routines` message of the host's: the reply of a verb the page asked ends its ask; a compile's word is shown when it is the newest ask's. @param {any} m */
    message(m) {
      if (m.ok !== undefined && VERB[m.action] && m.action !== 'compiled' && m.action !== 'interrupted')
        inflight.reply(`routines.${VERB[m.action]}`);
      if (m.req == null || m.req !== seq)
        return; // an older ask's word (a superseded one's progress, a late answer): not the form's
      if (m.action === 'progress') {
        inflight.stir('routines.compile');
        if (state.phase === 'compiling')
        set({ fraction: m.fraction });
        return;
      }
      if (m.action === 'superseded')
        return; // a newer ask took its place: that one's answer is the one shown
      inflight.reply('routines.compile');
      if (state.phase !== 'compiling')
        return; // an edit came after this ask was sent: its answer is no longer the form's (the edit's own ask follows)
      if (m.action === 'interrupted') { // a Stop passed it while it waited: ask again, once (a Stop that keeps coming is the operator's)
        if (retried)
          failed(m, 'Stopped'); else {
          retried = true;
          fire();
        }
        return;
      }
      if (m.action === 'compiled')
        m.ok ? set({ phase: 'ready', error: '', shown: { ...asked, data: m.data } }) : failed(m);
    },
    /** the host refused the compile command itself (the page's refusal sink: a lease, a paused hub): the form's answer is that. @param {string} text */
    refusal(text) {
      if (state.phase === 'compiling')
      set({ phase: 'failed', error: text, shown: null });
    },
    /** a new session or a lost line: nothing asked is answered */
    forget() {
      clear(timer);
      timer = 0;
      want = null;
      seq++;
      set({ phase: 'idle', fraction: null, error: '', shown: null });
    },
  };
}
