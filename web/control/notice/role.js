// The one writer of a message's role (Phase 3c): the live region of a feedback node is set here, and nowhere else under web/control
// (tests/control_notice_ast.test.mjs holds it). LEVEL_ROLE maps a level to its role: polite (role=status), assertive (role=alert).
export const LEVEL_ROLE = Object.freeze({ polite: 'status', assertive: 'alert' });

// the one writer of a node's role (null: none). An unchanged role is not written.
export function setRole(node, role) {
  if (role == null) {
    if (node.hasAttribute('role'))
    node.removeAttribute('role');
    return;
  }
  if (node.getAttribute('role') !== role)
    node.setAttribute('role', role);
}

export function levelRole(level) {
  if (!(level in LEVEL_ROLE))
    throw new TypeError(`notice: level must be 'polite' or 'assertive', got ${String(level)}; fix: notice({ level: 'polite' })`);
  return LEVEL_ROLE[level];
}
