// The first-use card over the 3D view: the core gestures in four rows, dismissed with a click, a key or "Got it" and
// remembered (localStorage; without it, shown once per page). Nothing runs after it is gone. Shown when the hands
// first become available (the simulated machine, Hands on).
const KEY = 'sp2.disturb.intro';
const ROWS = [
  ['✋', 'Click the plate', 'a hit — hold to charge it'],
  ['↗', 'Drag on the plate', 'a push · Shift on release keeps it · wiggle, then L: loop it'],
  ['↻', 'Drag the rim (or Alt)', 'a twist'],
  ['💨', 'Drag the ball · the table', 'wind · a shake'],
];

export function seen() { try { return localStorage.getItem(KEY) === '1'; } catch { return false; } }
const remember = () => { try { localStorage.setItem(KEY, '1'); } catch { /* private window: once per page */ } };

// stage: the element the card floats over; returns {show(), hide()}
export function makeIntro(stage) {
  let box = null, shown = seen();
  const hide = () => { box?.remove(); box = null; remember(); shown = true; window.removeEventListener('keydown', onKey, true); };
  function onKey(e) { if (e.key === 'Escape' || e.key === 'Enter') hide(); }
  return {
    show() {
      if (shown || box) return;
      box = document.createElement('div');
      box.className = 'gest-intro';
      box.setAttribute('role', 'dialog');
      box.setAttribute('aria-label', 'Hands: how to disturb the machine');
      const list = document.createElement('ul');
      for (const [ic, head, text] of ROWS) {
        const li = document.createElement('li');
        li.append(Object.assign(document.createElement('span'), { className: 'ic', textContent: ic }),
          Object.assign(document.createElement('b'), { textContent: head }), ` ${text}`);
        list.append(li);
      }
      const ok = Object.assign(document.createElement('button'), { className: 'btn primary', textContent: 'Got it' });
      ok.addEventListener('click', hide);
      box.append(Object.assign(document.createElement('div'), { className: 'gest-intro-h', textContent: 'Hands on the machine' }), list, ok);
      stage.append(box);
      window.addEventListener('keydown', onKey, true);
    },
    hide,
  };
}
