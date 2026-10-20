// Physically based finishes by part category. The CAD gives each part a color
// and a coarse finish key (catalog.json finishes: matte, metal, bearing, rod,
// motor, pcb, satin, clear); this refines roughness, metalness and how much of
// the environment a surface reflects, by what the part is made of. Colors stay
// the CAD's (parts are identified by them). Rules match the part's leaf name
// (catalog.json names, digits and leg indices irrelevant) first-match-wins;
// parts that match none keep their finish key's own values.
// Categories: steel (bearing races, ground shafts, fasteners), brass (bearing
// cages, threaded inserts), aluminium (rods, motor housings), printed (the
// dark 3D-printed PETG/PLA structure and the colored frame), rubber (belts),
// pcb (solder mask), acrylic (see-through plate and cover).

/** [category, test on the leaf name, optional finish key it applies to]
 * @type {[string, RegExp, string?][]} */
const RULES = [
  ['aluminium', /^(rod|shaft)$/, 'rod'], // crank shaft and the rod tube
  ['brass', /^bearing_.*cage$/],
  ['brass', /^insert/],
  ['steel', /^bearing_.*(inner|outer)$/],
  ['steel', /^bearing_\d/], // the gearbox's catalog bearings
  ['steel', /^(screw|set_screw|nut|washer|bolt|axle|shaft|standoff)(_|$)/],
  ['rubber', /^belt/],
  ['aluminium', /^(stepper|driver_housing|motor_block)/],
  ['pcb', /^(driver_pcb|board|header)/],
  ['printed', /./, 'matte'],
];

// roughness, metalness, envMapIntensity (reflection strength; the PMREM room
// is the only thing a metal can reflect, so metals take more of it)
export const CATEGORIES = {
  steel:     { roughness: 0.26, metalness: 0.95, envMapIntensity: 1.0 },
  brass:     { roughness: 0.38, metalness: 0.85, envMapIntensity: 0.9 },
  aluminium: { roughness: 0.38, metalness: 0.7,  envMapIntensity: 0.9 },
  printed:   { roughness: 0.55, metalness: 0,    envMapIntensity: 0.55 },
  rubber:    { roughness: 0.92, metalness: 0,    envMapIntensity: 0.25 },
  pcb:       { roughness: 0.4,  metalness: 0,    envMapIntensity: 0.6 },
  // acrylic: lit it is bright, and at the CAD's opacity 0.3 it milks the parts below (blue turns periwinkle): 0.2, and little reflection
  acrylic:   { roughness: 0.12, metalness: 0,    envMapIntensity: 0.3, opacity: 0.2 },
  satin:     { roughness: 0.4,  metalness: 0.2,  envMapIntensity: 0.7 },
};

// a finish key with no rule match (and nothing in CATEGORIES): the catalog's own
const FINISH_ENV = { matte: 0.55, satin: 0.7, rod: 0.9, metal: 1.0, bearing: 1.0, motor: 0.8, pcb: 0.6, clear: 0.3 };

// name: the part's catalog path ("legs/leg_0/drive/gearbox/screw_3"); finish:
// its finish key. Returns the category name.
export function categoryOf(name, finish) {
  const leaf = name.slice(name.lastIndexOf('/') + 1);
  if (finish === 'clear') return 'acrylic';
  if (finish === 'satin') return 'satin';
  for (const [cat, re, only] of RULES) if ((!only || only === finish) && re.test(leaf)) return cat;
  return null;
}

// the PBR values to lay over a finish `pbr` (the catalog's roughness/metalness)
export function lookOf(name, finish, pbr) {
  const cat = categoryOf(name, finish);
  return cat ? { ...CATEGORIES[cat] } : { ...pbr, envMapIntensity: FINISH_ENV[finish] ?? 0.55 };
}
