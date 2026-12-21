// The Camera panel's picture on a real machine: what the camera under the cover really sees, the hub's MJPEG proxy of camd
// (host/camera/camproxy.py: /api/camera/stream, grey 640x480, camd's 5 fps cap), in place of the model's view (eyeview.js).
// Nothing is drawn over it and no offset is applied: the picture is the camera's own. The stream is read here, frame by frame
// (multipart/x-mixed-replace, each part with its Content-Length), not given to an <img>: an <img> says nothing when the stream
// ends or stalls and would sit on the last frame as if it were live. The picture is shown only once a frame has come, and is
// hidden again (the words in its place) when the stream is refused, ends, or sends no frame for policy.camera.stall ms: camd not
// running, the device lost, every client slot taken, stopped. It is asked for again every policy.camera.retry ms and never falls
// back to the model's view, which would pass for the real one. The stream is held only while shown (the proxy gives 2 clients,
// camd 3) and its connection is let go on every way out.
import { num } from 'hwc/ui/format.js';
import { token } from 'hwc/shared/tokens.js';
import { policy } from '../policy.js';
import { el } from '../ui.js';
import { stateWord } from '../notice/index.js';
import { hubTarget } from '../hubtarget.js';
import { getJsonAny } from '../../shared/fetch.js';

const STREAM = '/api/camera/stream', STATUS = '/api/camera/status'; // this tab's machine's (hubtarget.js origin)
const SIZE = [640, 480]; // camd's grey frame (vision/camd_http.py), 4:3 as the sensor
const WORDS = {
  down: 'camera offline: camd is not running (felix: deploy/camd.command, in Terminal)',
  dead: 'camera lost: camd cannot read the device',
};
const CRLF2 = [13, 10, 13, 10];
const MAX_HEAD = 1024; // bytes: a part's header is ~70; none found within this is not a multipart stream
const MAX_PART = 4 * 1024 * 1024; // bytes: a 640x480 grey JPEG is tens of kB; a length beyond this is a broken stream, not a frame to wait for

// the index of the first CRLFCRLF in bytes, or -1
function headerEnd(bytes) {
  for (let i = 0; i + 3 < bytes.length; i++)
    if (CRLF2.every((c, k) => bytes[i + k] === c))
    return i;
  return -1;
}

// body (a ReadableStream of multipart parts) -> each part's payload (a Uint8Array); returns when the stream ends
async function* parts(body) {
  const reader = body.getReader(), head = new TextDecoder();
  let buf = new Uint8Array(0);
  for (;;) {
    for (;;) { // every whole part in the buffer
      const end = headerEnd(buf);
      if (end < 0) {
        if (buf.length > MAX_HEAD)
          throw new Error('no part header in the stream');
        break;
      }
      const len = Number(/content-length:\s*(\d+)/i.exec(head.decode(buf.subarray(0, end)))?.[1]);
      if (!(len > 0 && len <= MAX_PART))
        throw new Error(`a stream part with Content-Length ${len}`); // none (NaN), 0, or beyond a frame
      if (buf.length < end + 4 + len)
        break;
      yield buf.slice(end + 4, end + 4 + len);
      buf = buf.slice(end + 4 + len);
    }
    const { done, value } = await reader.read();
    if (done)
      return;
    const next = new Uint8Array(buf.length + value.length);
    next.set(buf);
    next.set(value, buf.length);
    buf = next;
  }
}

// the words for a stream that did not run, from the hub's status (asked once per failure, never polled): `refused` is the hub's answer
// to the request itself, otherwise a stream that began and then ended or stalled. The status is read whatever its HTTP status:
// camd down/dead answer 503 with the diagnosis in the body (camproxy.py, camd_http.py), so a throwing read would lose it.
async function why(refused) {
  try {
    const s = await getJsonAny(hubTarget.origin() + STATUS, { cache: 'no-store', signal: AbortSignal.timeout(policy.camera.stall) });
    if (s?.camera !== 'ok')
      return (Object.hasOwn(WORDS, s?.camera) && WORDS[s.camera]) || `camera unavailable (${s?.camera ?? 'no status'})`;
    return refused ? 'camera busy: every stream slot is taken (another control page tab)'
      : 'camera stream stopped: no frame could be shown';
  } catch {
    return 'camera unreachable: the hub did not answer';
  }
}

// -> {node, show(on), overlay(est)}: the stream is open only while on. decode(jpeg Blob) -> a drawable with close(): the browser's createImageBitmap
export function liveCam({ decode = (blob) => createImageBitmap(blob) } = {}) {
  const canvas = el('canvas', { class: 'livecam' });
  [canvas.width, canvas.height] = SIZE;
  const ctx = canvas.getContext('2d', { alpha: false });
  const ov = el('canvas', { class: 'livecam-ov' });
  [ov.width, ov.height] = SIZE;
  const ovCtx = ov.getContext('2d');
  const note = el('div', { class: 'livecam-note' }, '');
  const node = el('div', { class: 'livecam-box off' }, canvas, ov, note); // no picture until a frame has come: never a stale one
  const clearOverlay = () => {
    ovCtx?.clearRect(0, 0, ov.width, ov.height);
  };
  const drawOverlay = (est) => {
    if (!ovCtx)
      return;
    clearOverlay();
    if (!est?.px || !est?.cam_size)
      return;
    const sx = ov.width / Math.max(est.cam_size[0], 1);
    const sy = ov.height / Math.max(est.cam_size[1], 1);
    const x = est.px[0] * sx;
    const y = est.px[1] * sy;
    const rx = est.d_px ? (est.d_px * 0.5) * sx : 18;
    const ry = est.d_px ? (est.d_px * 0.5) * sy : 18;
    const amber = token('--amber');
    ovCtx.save();
    ovCtx.strokeStyle = amber;
    ovCtx.lineWidth = 2.5;
    ovCtx.beginPath();
    ovCtx.ellipse(x, y, Math.max(rx, 8), Math.max(ry, 8), 0, 0, Math.PI * 2);
    ovCtx.stroke();
    ovCtx.beginPath();
    ovCtx.moveTo(x - 10, y);
    ovCtx.lineTo(x + 10, y);
    ovCtx.moveTo(x, y - 10);
    ovCtx.lineTo(x, y + 10);
    ovCtx.stroke();
    if (est.pos) {
      ovCtx.font = `600 13px ${token('--font-mono')}`;
      ovCtx.fillStyle = amber;
      ovCtx.fillText(`(${num(est.pos[0], 1)}, ${num(est.pos[1], 1)}) mm`, Math.max(4, Math.min(x + 12, ov.width - 140)), Math.max(y - 10, 16));
    }
    ovCtx.restore();
  };
  const say = (words) => {
    node.classList.add('off');
    clearOverlay();
    stateWord(note, words);
  };
  let run = null, retry = null; // the stream being read (its AbortController), the timer of the next ask
  const stop = () => {
    policy.clear(retry);
    retry = null;
    run?.abort();
    run = null;
  };
  async function open() {
    const ctl = new AbortController();
    run = ctl;
    say('camera: connecting');
    let stall = null, refused = false;
    const watch = () => {
      policy.clear(stall);
      stall = policy.after(() => ctl.abort(), policy.camera.stall);
    };
    try {
      watch();
      const r = await fetch(hubTarget.origin() + STREAM, { signal: ctl.signal });
      if (!r.ok || !r.body) {
        refused = r.status === 503;
        throw new Error(`stream ${r.status}`);
      } // 503: the proxy's or camd's "full or down"
      for await (const jpeg of parts(r.body)) {
        const pic = await decode(new Blob([jpeg]));
        try {
          if (run !== ctl)
            return; // shut (or shut and opened again) while the frame was decoded
          ctx.drawImage(pic, 0, 0, canvas.width, canvas.height);
        } finally {
          pic.close?.();
        }
        if (node.classList.contains('off')) {
          node.classList.remove('off');
          stateWord(note, '');
        }
        watch();
      }
    } catch { /* the words below say what happened */ } finally {
      policy.clear(stall);
      ctl.abort();
    }
    if (run !== ctl)
      return;
    say('camera: asking the hub'); // the stale picture is gone while the status is asked
    // the next ask is timed before the status is asked: a status that never answers (a hub with its loop blocked) must not end the retries
    retry = policy.after(() => {
      if (run === ctl) {
      run = null;
      open();
    }
    }, policy.camera.retry);
    const words = await why(refused);
    if (run === ctl)
      say(words); // not if shut, or already asking again (a newer stream's words are its own)
  }
  return {
    node,
    overlay: drawOverlay,
    show(on) {
      if (on === (run !== null))
        return;
      stop();
      if (on)
        open(); else
        say('');
    },
  };
}
