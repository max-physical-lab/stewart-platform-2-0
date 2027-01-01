// The control page's entry (web/control.html): start.js draws the startup and calls build (page.js) once the host's hello and the model are in.
import { build } from './page.js';
import { fail } from './loader.js';
import { log, setPlainWords } from 'hwc/control/plain.js';
import { CONFIRM_TABLE, PLAIN_WORDS } from './plan.js';
import { setConfirmTable } from 'hwc/control/proto/confirm.js';
import { start } from './start.js';

setPlainWords(PLAIN_WORDS); // this machine's refusal and need words (plan.js), before any refusal can arrive
setConfirmTable(CONFIRM_TABLE); // this machine's confirmation table (plan.js), before the first command
start(build).catch((e) => {
  log('startup', e.message);
  fail(null, 'Failed'); // the stage under way
  throw e;
});
