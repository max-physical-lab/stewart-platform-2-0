// The control page's entry (web/control.html): start.js draws the startup and calls build (page.js) once the host's hello and the model are in.
import { build } from './page.js';
import { boot } from '../shared/boot.js';
import { askAt } from '../shared/inspect.js';
import { freshAt } from '../shared/fresh.js';
import { fail } from 'hwc/control/loader.js';
import { log } from 'hwc/control/plain.js';
import { start } from 'hwc/control/start.js';

start(build, { boot, askAt, freshAt }).catch((e) => {
  log('startup', e.message);
  fail(null, 'Failed'); // the stage under way
  throw e;
});
