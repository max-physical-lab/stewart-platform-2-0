// The line under the view: the one place the hands say a word (a live reading, a result, a refusal). A popover in the top layer
// (gestui.css), over the desk's windows, which the Time window would cover under the view. A result or a refusal is a note (form
// 1, announced); a live reading is not. The cap's meter (.gest-meter, not the kit's meter: no label, no track or value cell, and
// a tick) shows with a live reading that has a share of the cap.
import { setVar } from 'hwc/control/style.js';
import { el } from 'hwc/control/ui.js';
import { inlineNote } from 'hwc/control/notice/index.js';

const TONES = ['live', 'ok', 'bad'];
// the words a result reads in plain English: view.js and model.js say 'settled X s' and 'not settled'; the line says at rest
export const plainWords = (t) => t.replace(/not settled/g, 'not at rest').replace(/settled (\d+(?:\.\d+)?) s/g, 'at rest after $1 s')
  .replace(/ · /g, ', ');

// returns {say(text, tone, frac), result(text, tone), clearSay(), dispose()}
export function makeLine() {
  const line = el('div', { class: 'gest-line', popover: 'manual' });
  const words = inlineNote(1); // the line's words: a result or a refusal is a note (form 1); a live reading is not announced
  words.root.classList.add('gest-words');
  const fill = el('i', { class: 'fill' });
  const meter = el('span', { class: 'gest-meter' }, fill, el('b', { class: 'tick' }));
  line.append(words.root, meter);
  document.body.append(line);
  const lineOn = (on) => {
    if (on !== line.matches(':popover-open'))
    (on ? line.showPopover() : line.hidePopover());
  };
  function show(text, tone, frac) {
    lineOn(true);
    line.dataset.tone = TONES.includes(tone) ? tone : '';
    words.set(text, tone === 'ok' || tone === 'bad' ? tone : '');
    meter.hidden = frac === undefined;
    if (frac !== undefined)
      setVar(fill, '--bar-w', `${Math.round(100 * Math.min(1, Math.max(0, frac)))}%`);
  }
  return {
    say: show,
    result(text, tone) {
      show(plainWords(text), tone);
    }, // a result or a refusal stays until the next press says otherwise
    clearSay() {
      lineOn(false);
    },
    dispose() {
      line.remove();
    },
  };
}
