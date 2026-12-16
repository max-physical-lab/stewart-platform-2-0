// Reload prompt: the host was rebuilt (its commit, hello.build, differs from the one this page first
// met), so the page's code may no longer speak its protocol. The first hello fixes the baseline; a
// later one with another build shows a banner whose Reload reloads the page. No build (outside git)
// never prompts. Does not reload by itself: the user may be mid-move.
import { button, el } from './ui.js';
import { liveNode } from './notice/index.js';

// stale(seen, build) -> true when a host with `build` is not the one `seen` (null: none met yet). Pure.
export const stale = (seen, build) => seen != null && build != null && build !== seen;

// -> {root, hello(build)}; root: append once to the body. reload: what Reload runs (default: location.reload).
export function reloadPrompt(reload = () => location.reload()) {
  let seen = null;
  const go = button('Reload', () => reload(), { variant: 'primary' });
  const root = liveNode(el('div', { class: 'sys paused-badge rebuilt-badge', hidden: '' },
    el('b', {}, 'Host rebuilt'), el('span', { class: 'when' }, 'this page may be out of date'), go), 'assertive');
  return {
    root,
    hello(build) {
      if (seen == null)
        seen = build ?? null;
      root.hidden = !stale(seen, build ?? null);
    },
  };
}
