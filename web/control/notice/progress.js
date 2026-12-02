// Form 2, the progress row: a host job's bar and its words (web/control/notice/index.js lists the five forms).
import { progressRow } from '../ui.js';

/**
 * Form 2: a host job's progress row (the kit's progressRow). show({ value, max, text }) | show(null) (hidden). Not live unless { live: true }:
 * live (role=status) is for a row whose words are milestones (a stage, no percent). A row that changes per frame is not announced.
 * @param {{ live?: boolean }} [opts]
 */
export function progress({ live = false } = {}) {
  return progressRow({ live });
}
