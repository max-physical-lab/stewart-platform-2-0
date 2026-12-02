// The announcement invariant (one assertive announcement per outcome): a page's refusal or unanswered Stop is said by exactly one node
// that is assertive (role=alert or aria-live=assertive). assertiveIn(...roots) lists the non-empty assertive texts in the given windows'
// roots; mustSayOnce(label, roots, want) asserts exactly one, and that it reads `want` (a string, or a RegExp). Reusable by any verb class.
import assert from 'node:assert/strict';

const isAssertive = (n) => n.getAttribute?.('role') === 'alert' || n.getAttribute?.('aria-live') === 'assertive';

/** The non-empty assertive texts under the roots, each node once, in document order. */
export function assertiveIn(...roots) {
  const nodes = new Set();
  for (const r of roots) for (const n of [r, ...r.querySelectorAll('*')]) if (isAssertive(n)) nodes.add(n);
  return [...nodes].map((n) => n.textContent).filter((t) => t !== '');
}

/** Asserts exactly one assertive announcement under the roots (and that it reads `want`, when given). Returns its text. */
export function mustSayOnce(label, roots, want = null) {
  const got = assertiveIn(...roots);
  assert.equal(got.length, 1, `${label}: one assertive announcement, got ${JSON.stringify(got)}`);
  if (want instanceof RegExp) assert.match(got[0], want, `${label}: the announcement`);
  else if (want !== null) assert.equal(got[0], want, `${label}: the announcement`);
  return got[0];
}
