// Physical parameters of the simulator, and where each comes from.
// MEASURED   = bench data / CAD geometry (exact for the model in hand)
// ASSUMED    = typical values, not yet measured on this hardware: every one
//              has an experiment in docs/mechanics.md that replaces it.
import { combine, meshProps } from './massprops.js';

export const ASSUMED = {
  // densities (kg/m³) by catalog finish (twin/catalog.py FINISHES)
  density: {
    matte: 1240 * 0.75, // FDM PLA/PETG, ~75 % effective fill (walls + infill)
    metal: 7850, // steel screws, inserts, bearings
    rod: 2700, // rod / crank shaft taken as aluminium
    clear: 1190, // acrylic moving plate
  },
  // 42-size stepper, 40 mm body (CAD: stepper volume / 42² face ≈ 37–40 mm)
  rotorInertia: 54e-7, // kg·m², J0 (typical 42×40 datasheets 54–57 g·cm²)
  stageEfficiency: 0.95, // GT2 belt stage (typ. 0.95–0.98)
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
  const ctr = rig.platform.center, h = rig.platform.home.t;
  const payload = { m: a.payload.m, I: new Array(9).fill(0),
    c: [ctr[0] + a.payload.c[0], ctr[1] + a.payload.c[1], ctr[2] + a.payload.c[2] - h[2]] };
  const gb = rig.gearbox;
  if (!gb) throw new Error('rig.json has no gearbox (build with cad/full_gearbox.step)');
  const iAxis = (grp) => a.density.matte * 1e-15 * gb.groups[grp].I_axis_mm5; // printed pulleys
  const N = gb.ratio, n2 = gb.stages[1].ratio;
  return {
    legs, platform: combine([plate, payload].filter((x) => x.m > 0)), ratio: N,
    efficiency: a.stageEfficiency ** gb.stages.length,
    rotorInertia: a.rotorInertia,
    // crank-side inertia of everything that spins inside the gearbox
    driveInertia: N ** 2 * (a.rotorInertia + iAxis('motor')) + n2 ** 2 * iAxis('intermediate'),
    groups: { motor: iAxis('motor'), intermediate: iAxis('intermediate'), output: iAxis('output') },
  };
}
