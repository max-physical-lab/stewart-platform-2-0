// The page's verb rows for the control tests: the host's hello.verbs as tests/verb_rows.json pins them (tests/test_handler_registry.py
// regenerates it). A test that builds a page command (web/control/proto/cmd.js) loads them first: a row this fixture lacks is a RangeError.
import { readFileSync } from 'node:fs';
import { beforeEach } from 'node:test';
import { setVerbs } from 'hwc/control/verbmsg.js';
import { inflight } from 'hwc/control/proto/inflight.js';
import { setPlainWords } from 'hwc/control/plain.js';
import { PLAIN_WORDS, CONFIRM_TABLE } from '../web/control/plan.js';
import { setConfirmTable } from 'hwc/control/proto/confirm.js';

setConfirmTable(CONFIRM_TABLE); // this machine's confirmation table (plan.js), as main.js sets it

setPlainWords(PLAIN_WORDS); // this machine's refusal and need words (plan.js), as the page sets them

export const VERB_ROWS = JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'));
export function useVerbRows() { setVerbs(VERB_ROWS); }
// a frame as the bus hands it: the in-flight commands it shows are confirmed first (web/control/main.js registers that stage), then the window reads it
// each test is a fresh page: the in-flight store (web/control/proto/inflight.js) is the page's, so a command one test left asking is not the next test's
beforeEach(() => inflight.clear());
export function confirmed(frame) { inflight.frame(frame); return frame; }

export { POWER_RIG } from '../web/control/power/rig.js'; // the Machine window's arguments, the same object page.js hands it
