// The card skeleton the Disturb, Pitcher and Calibrate windows share (Phase 9): one desk card (desk.add) whose one status line is the
// card's inline note (form 1, web/control/notice/index.js inlineNote), and failed(msg): a refusal on that line (tone 'bad'). Its status is the window
// contract's status member (web/control/window/defineWindow.js). The caller builds the note first (the card's own closures write it) and places its
// root in the body: the skeleton adds no node, so each card's DOM is the one it had. Who uses which part: Disturb and Pitcher take win and
// failed (their refusals land on the note); Calibrate takes win and status only (its panel writes the note itself, so failed is not called there). Not in the skeleton, on purpose: the lock (each card's
// controls wait on the gate in its own way: a bound Apply, a per-control state, a paint of many) and the cancel (no card has one).
import { inlineNote } from '../notice/index.js';

/**
 * @param {{ add: (o: object) => any }} desk the page's desk (web/control/win/desk.js) or a test's
 * @param {{ status?: ReturnType<typeof inlineNote>, id: string, title: string, sizes: string[], widths: object, [k: string]: any }} spec
 *   the desk.add() fields (kind is 'card'); status: the card's note, which the caller already placed in its body
 * @returns {{ win: any, status: ReturnType<typeof inlineNote>, failed: (msg: string) => void }}
 */
export function makeCard(desk, { status, ...spec }) {
  if (!status || typeof status.set !== 'function')
    throw new TypeError('makeCard: status is the card\'s inlineNote (notice/index.js); fix: makeCard(desk, { status: inlineNote(), ... })');
  const win = desk.add({ kind: 'card', ...spec });
  return { win, status, failed: (msg) => status.set(msg, 'bad') };
}
