// The pages' forward chain (web/kin/placement.js jointState) for the Python
// tests (tests/test_web_fk.py): node tests/fk_place.mjs rig.json '[[pose, joints], …]'
// -> [{part id: {R, t}}, …], every part where the page draws it.
import { readFileSync } from 'node:fs';
import { jointState } from '../web/kin/placement.js';

const rig = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const cases = JSON.parse(process.argv[3]);
console.log(JSON.stringify(cases.map(([pose, joints]) => Object.fromEntries(jointState(rig, pose, joints).place))));
