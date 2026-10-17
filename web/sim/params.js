// Physical parameters of the simulator, and where each comes from.
// MEASURED   = bench data / CAD geometry (exact for the model in hand)
// ASSUMED    = typical values, not yet measured on this hardware: every one
//              has an experiment in docs/mechanics.md that replaces it.
import { combine, meshProps } from './massprops.js';
import materials from './materials.json' with { type: 'json' }; // shared with twin/mass.py

const KG_M3 = 1000; // per g/cm³
export const PRINT = { density: materials.print.density * KG_M3, fill: materials.print.fill };

export const ASSUMED = {
  // densities (kg/m³) by catalog finish (twin/catalog.py FINISHES): materials.json
  density: { matte: PRINT.density * PRINT.fill,
    ...Object.fromEntries(Object.entries(materials.density).map(([k, v]) => [k, v * KG_M3])) },
  // Rotor J0, MEASURED on the printed-load bench (docs/hardware/servo42d-model.md §9):
  // rotor + part = 293 g·cm² (collinear 1 A coin fit) minus the 10.0 g part at
  // uniform density = 129. The part's real density distribution puts J0 in 80–165.
  // Must match servo.json "fixed.j0": the torque ceiling is J0·A_MAX = 0.38 N·m.
  rotorInertia: 129e-7, // kg·m²
  stageEfficiency: materials.stage_efficiency, // per GT2 belt stage (typ. 0.95–0.98)
  payload: { m: 0, c: [0, 0, 20] }, // kg, mm above the plate center at home
};

export const G = 9.81; // m/s²

// One rigid body from catalog part ids (CAD frame): {m kg, c mm, I kg·mm²}.
export function bodyProps(ids, geometries, byId, density = ASSUMED.density) {
  return combine(ids.map((id) => {
    const e = byId.get(id), rho = density[e.finish];
    if (rho === undefined) throw new Error(`no density for finish ${e.finish} (${e.name})`);
    const { V, c, I } = meshProps(geometries.get(id));
    const k = rho * 1e-9; // kg per mm³
    return { m: k * V, c, I: I.map((x) => k * x) };
  }));
}

// Mechanism mass model: per leg body + platform (plate, payload) + drive
// rotating groups (kg·m² about their own axes, incl. the rotor).
export function mechModel(scene, rig, a = ASSUMED) {
  const byId = new Map(scene.catalog.parts.map((e) => [e.id, e]));
  const legs = rig.legs.map((g) => rig.bodies.map((b) => bodyProps(g.bodies[b], scene.geometries, byId, a.density)));
  const plate = bodyProps(rig.platform.ids, scene.geometries, byId, a.density);
  // payload offset is given in the plate frame at home -> CAD frame (home = R·x_cad + t)
  const ctr = rig.platform.center, { R, t } = rig.platform.home;
  const w = [0, 1, 2].map((k) => ctr[k] + a.payload.c[k] - t[k]);
  const payload = { m: a.payload.m, I: new Array(9).fill(0),
    c: [0, 1, 2].map((k) => R[0][k] * w[0] + R[1][k] * w[1] + R[2][k] * w[2]) };
  const gb = rig.gearbox;
  if (!gb) throw new Error('rig.json has no gearbox (build with cad/full_gearbox.step)');
  const iAxis = (grp) => a.density.matte * 1e-15 * gb.groups[grp].I_axis_mm5; // printed pulleys
  const [s1, s2] = gb.stages, N = gb.ratio, n2 = s2.ratio, eta = a.stageEfficiency;
  // a belt moves at its small pulley's pitch speed: m·r² on that shaft
  const belt = (s) => a.density.belt * 1e-9 * s.belt_mm3 * ((s.z_drive * s.pitch_mm * 1e-3) / (2 * Math.PI)) ** 2;
  return {
    legs, platform: combine([plate, payload].filter((x) => x.m > 0)), ratio: N,
    efficiency: eta ** gb.stages.length,
    rotorInertia: a.rotorInertia,
    // crank-side inertia of everything spinning in the gearbox, reflected
    // through the stage losses (forward power flow): τ_crank = η·N·(τ_m − J·N·q̈)
    driveInertia: eta ** 2 * N ** 2 * (a.rotorInertia + iAxis('motor') + belt(s1))
      + eta * n2 ** 2 * (iAxis('intermediate') + belt(s2)),
    groups: { motor: iAxis('motor'), intermediate: iAxis('intermediate'), output: iAxis('output'),
      belt1: belt(s1), belt2: belt(s2) },
  };
}
