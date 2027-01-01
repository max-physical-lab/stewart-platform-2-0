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

// The Machine card's machine arguments (hwc/control/power.js powerCard: recovery, checking, titles), as page.js builds it:
// a test building the card on its own passes ...POWER_RIG so the card is this machine's, calibrate button and all.
import { calibrateButton, calibrating, dismissButton, failureOf, lost, offered, restartButton, slidOf, stepOf, trouble } from '../web/control/power/recovery.js';

export const POWER_RIG = {
  recovery: { calibrateButton, dismissButton, restartButton, calibrating, trouble, failureOf, offered, slidOf, stepOf, lost },
  checking: 'Checking the legs: the plate moves about 3 mm',
  titles: { enable: 'Hold here with the motors on. From off, the plate first moves about 3 mm and back',
    release: 'Let go of the plate', motorOn: "Cut the motors' power: the plate sinks" },
};
