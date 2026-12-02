// Material categories (hwc/web/shared/materials.js): part names from catalog JSON
// land in the right category; parts of no category keep their finish's values.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { CATEGORIES, categoryOf, lookOf } from 'hwc/shared/materials.js';

test('part names map to their material category', () => {
  const at = (name, finish) => categoryOf(`legs/leg_0/${name}`, finish);
  assert.equal(at('drive/gearbox/screw_3', 'metal'), 'steel');
  assert.equal(at('drive/gearbox/nut_1', 'metal'), 'steel');
  assert.equal(at('drive/motor/shaft', 'metal'), 'steel');
  assert.equal(at('crank/shaft', 'rod'), 'aluminium');
  assert.equal(at('rod/rod', 'rod'), 'aluminium');
  assert.equal(at('rod/bearing_Rr_1_inner', 'bearing'), 'steel');
  assert.equal(at('rod_yoke/bearing_Rr_2_cage', 'bearing'), 'brass');
  assert.equal(at('drive/gearbox/bearing_35x47x7', 'matte'), 'steel');
  assert.equal(at('drive/gearbox/insert_4', 'metal'), 'brass');
  assert.equal(at('drive/gearbox/belt_2', 'matte'), 'rubber');
  assert.equal(at('drive/motor/stepper motor', 'motor'), 'aluminium');
  assert.equal(at('drive/motor/driver_pcb_part_1', 'pcb'), 'pcb');
  assert.equal(at('fork/half_a', 'matte'), 'printed');
  assert.equal(categoryOf('platform/moving_plate', 'clear'), 'acrylic');
  assert.equal(categoryOf('frame/center_ring', 'satin'), 'satin');
});

test('lookOf: a category replaces the finish values, a miss keeps them', () => {
  assert.deepEqual(lookOf('legs/leg_0/fork/half_a', 'matte', { roughness: 0.7, metalness: 0 }), CATEGORIES.printed);
  const miss = lookOf('frame/mystery', 'metal', { roughness: 0.35, metalness: 0.85 });
  assert.equal(miss.roughness, 0.35);
  assert.equal(miss.metalness, 0.85);
  assert.ok(miss.envMapIntensity > 0);
});
