// The control page's entry (web/control.html): start.js draws the startup and calls build (page.js) once the host's hello and the model are in.
import { build } from './page.js';
import { fail } from './loader.js';
import { log } from 'hwc/control/plain.js';
import { start } from './start.js';

start(build).catch((e) => {
  log('startup', e.message);
  fail(null, 'Failed'); // the stage under way
  throw e;
});
