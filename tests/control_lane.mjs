// A test's reason lane for a card built on its own (no window draws its line): the panels take their lane explicitly (web/control/notice/index.js
// reasonSlot: a lane is a rank and a visible(), and a card with no lane says nothing), so a test names it here.
import { reasonSlot } from '../web/control/notice/index.js';

export const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true });
