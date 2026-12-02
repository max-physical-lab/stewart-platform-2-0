// Agent page entry: hwc's agent page (hwc/web/agent.js: window.twin, ?view=&iso=&eye, read-only, no input handlers)
// plus this machine's way to a pose: URL params ?pose=x,y,z,r,p,y&collide=1&sim=<scenario>&playback=0.25.
// await twin.setPose(pose) has the host solve the pose (no IK in the page) and draws it;
// await twin.inspect(pose) has the host check collisions there (web/shared/inspect.js, space/ in Python) and highlights them;
// twin.simulate(script) has the host run it on the simulated machine (simview.js, host/session/simulate.py) and plays it
// back. The user's interactive page is control.html (control/), a separate tab with its own scene. twin.eye()
// (or &eye) looks through the camera under the cover; twin.view() leaves it.
import { startAgent } from 'hwc/agent.js';
import { boot } from './shared/boot.js';
import { agentSetup } from './shared/agent-setup.js';

const status = document.getElementById('status');

startAgent({
  status,
  home: false, // the host places the first picture (setPose), not the joints at zero
  boot, // this machine's bootstrap (shared/boot.js)
  setup: agentSetup(status), // the host's pose, the twin's operations (shared/agent-setup.js)
}).catch((e) => {
  status.textContent = `ERROR: ${e.message}`;
  throw e;
});
