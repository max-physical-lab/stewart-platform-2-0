// The control page's entry (web/control.html): start.js draws the startup and calls build (page.js) once the host's hello and the model are in.
import { build } from './page.js';
import { fail } from './loader.js';
import { start } from './start.js';

start(build).catch((e) => {
  fail(null, e.message); // the stage under way
  throw e;
});
