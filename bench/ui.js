// shared by the three bench pages: one state poll, one command post, text-only DOM writes
const $ = (id) => document.getElementById(id);
// text inputs, not type=number: an IME (Chinese, full-width) or a locale made number fields refuse '-' and '.'; NFKC folds full-width digits and signs
const num = (el) => parseFloat(el.value.normalize('NFKC').replace(/[−–—]/g, '-').replace(',', '.'));
// write only what changed, and nothing while an IME is composing: DOM churn beside a focused field can cancel a composition
const set = (el, t) => { if (el && el.textContent !== t) el.textContent = t; };
let composing = false;
addEventListener('compositionstart', () => (composing = true), true);
addEventListener('compositionend', () => (composing = false), true);

function say(t, err) {
  const m = $('msg');
  if (!m) return;
  m.textContent = t;
  m.className = err || /fail|not |still|no |refus/.test(t) ? 'err' : '';
}

async function post(body) {
  try {
    const r = await fetch('/api/cmd', { method: 'POST', body: JSON.stringify(body) });
    const { msg } = await r.json();
    say(msg);
    return msg;
  } catch { say('server not answering', true); }
}

// render(state) every interval; skipped while an IME composes so a focused field is not disturbed
function poll(render, ms = 250) {
  let busy = false;
  const tick = async () => {
    if (busy) return;
    busy = true;
    try {
      const s = await (await fetch('/api/state')).json();
      if (!composing) render(s);
    } catch { say('server not answering', true); }
    busy = false;
  };
  setInterval(tick, ms);
  tick();
}

// the page's own top-level nav: the current page is aria-current
for (const a of document.querySelectorAll('nav a')) if (a.pathname === location.pathname) a.setAttribute('aria-current', 'page');
