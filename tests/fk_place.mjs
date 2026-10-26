// The pages' placements for the Python tests (tests/test_web_fk.py):
//   node tests/fk_place.mjs rig.json '[[pose, joints], …]'
//     -> [{part id: {R, t}}, …], every part where the page draws it (hwc's tree FK over the v1 adapter: fk.js placeParts, rigv1.js fromRigV1);
//   node tests/fk_place.mjs rig.json '[pose, …]' bolted
//     -> [{plate, mounts}, …], the plate and its bolted mounts from the pose alone (placement.js bolted).
import { readFileSync } from 'node:fs';
import { placeParts } from 'hwc/shared/kin/fk.js';
import { fromRigV1 } from 'hwc/shared/kin/rigv1.js';
import { bolted } from '../web/shared/kin/placement.js';

const rig = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const cases = JSON.parse(process.argv[3]);
console.log(JSON.stringify(process.argv[4] === 'bolted' ? cases.map((pose) => bolted(rig, pose))
  : cases.map(([pose, joints]) => Object.fromEntries(placeParts(fromRigV1(rig), joints.flat(), { pose }).place))));
