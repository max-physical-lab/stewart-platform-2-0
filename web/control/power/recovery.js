import { bindLock } from '../gate/bind.js';
import { button, el, put } from '../ui.js';
import { cmd } from '../proto/cmd.js';

// Only the host's turn doubt opens this shortcut to the existing camera calibration.
export function makeCameraRecovery({ send, gate, status }) {
  const calibrate = bindLock(button('Calibrate with camera', () => {
    status.set('');
    const sent = cmd.run(send, 'calrun', 'vision.apply', {}, (r) => status.set(r.message, 'bad'));
    if (sent)
      status.set('Camera calibration requested. See Calibrate → Vision for progress.');
  }), gate, 'calrun.vision.apply');
  const why = el('p', { class: 'hint' });
  const row = el('div', { class: 'power-recovery', hidden: '' }, why, calibrate);
  return {
    row,
    show(doubt) {
      row.hidden = doubt == null;
      put(why, (doubt ?? '').replace(/^turn_doubt:\s*/, ''));
    },
  };
}
