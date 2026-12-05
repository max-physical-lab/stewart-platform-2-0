// The Camera panel's picture on a real machine: what the camera under the cover really sees, the hub's MJPEG proxy of camd
// (host/camera/camproxy.py: /api/camera/stream, grey 640x480, camd's 5 fps cap), in place of the model's view (eyeview.js).
// Nothing is drawn over it and no offset is applied: the picture is the camera's own. When the camera cannot be had the box
// says why (camd not running, the device lost, every client slot taken) and asks again; it never falls back to the model's
// view, which would pass for the real one. The stream is held only while shown (the proxy gives 2 clients, camd 3).
import { setVar } from '../style.js';
import { policy } from '../policy.js';
import { el, put } from '../ui.js';

const STREAM = '/api/camera/stream', STATUS = '/api/camera/status';
const SHAPE = '640 / 480'; // camd's grey frame (vision/camd_http.py), 4:3 as the sensor
const WORDS = {
  down: 'camera offline: camd is not running (felix: deploy/camd.command, in Terminal)',
  dead: 'camera lost: camd cannot read the device',
  ok: 'camera busy: every stream slot is taken (another page, the Calibrate vision card)',
};

// the words for a refused stream, from the hub's status (asked once per refusal, never polled)
async function why() {
  try {
    const s = await (await fetch(STATUS)).json();
    return WORDS[s?.camera] ?? `camera unavailable (${s?.camera ?? 'no status'})`;
  } catch {
    return 'camera unreachable: the hub did not answer';
  }
}

// -> {node, show(on)}: the stream is open only while on
export function liveCam() {
  const img = el('img', { class: 'livecam', alt: 'the real camera' });
  const note = el('div', { class: 'livecam-note' }, '');
  const node = setVar(el('div', { class: 'livecam-box' }, img, note), '--aspect', SHAPE);
  let on = false, timer = null;
  const release = () => { clearTimeout(timer); timer = null; img.removeAttribute('src'); };
  const open = () => { node.classList.remove('off'); put(note, ''); img.setAttribute('src', STREAM); };
  img.addEventListener('error', async () => {
    if (!on) return;
    release();
    node.classList.add('off');
    const words = await why();
    if (!on) return; // shut while the status was asked
    put(note, words);
    timer = setTimeout(open, policy.camera.retry);
  });
  return {
    node,
    show(next) {
      if (next === on) return;
      on = next;
      release();
      if (on) open(); else { node.classList.remove('off'); put(note, ''); }
    },
  };
}
