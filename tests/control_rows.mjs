// The page's verb rows for the control tests: the host's hello.verbs as tests/verb_rows.json pins them (tests/test_handler_registry.py
// regenerates it). A test that builds a page command (proto/cmd.js) loads them first: a row this fixture lacks is a RangeError.
import { readFileSync } from 'node:fs';
import { setVerbs } from '../web/control/verbmsg.js';

export const VERB_ROWS = JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'));
export function useVerbRows() { setVerbs(VERB_ROWS); }
