// The page's windows on one bus (refactor C, finding #5). A window registers what it does on the hello and on each frame, each at a stage;
// main.js keeps only the cross-panel steps (mode, gate, adoption, drag). Stages run lowest first; within one stage, in registration order.
// That is the page's order, and control_bus.test.mjs holds it.
//
// A frame runs the power and the lease first, then the in-flight commands' confirmations (proto/inflight.js), then the mode, the sim's pause, the gate (the controls' locks: before the refusals and the
// adoption, which read what it set), the refusals, the rebuilt world, the sim's windows, the pose (its place and adoption), the ball, and
// the instruments. The hello runs the windows' own state first, then the gate: the ball and the mode come after it.

/** hello stages */
export const HELLO = Object.freeze({ page: 1, gate: 2 });
/** frame stages */
export const FRAME = Object.freeze({ power: 10, lease: 20, inflight: 25, mode: 30, pause: 40, gate: 50, refusals: 60, world: 70, sim: 80, pose: 90, ball: 100, instruments: 110 });

export function makeBus() {
  const hellos = [], frames = [];
  let seq = 0;
  const insert = (list, stage, fn) => {
    list.push({ stage, seq: seq++, fn });
    list.sort((a, b) => a.stage - b.stage || a.seq - b.seq);
  };
  return {
    /** a window's steps: `hello: [stage, fn(hello)]`, `frame: [stage, fn(frame)]` (either may be absent) */
    add(name, /** @type {{ hello?: [number, Function], frame?: [number, Function] }} */ spec = {}) {
      const { hello, frame } = spec;
      if (hello) insert(hellos, hello[0], hello[1]);
      if (frame) insert(frames, frame[0], frame[1]);
      return name;
    },
    hello(m) { for (const s of hellos) s.fn(m); },
    frame(f) { for (const s of frames) s.fn(f); },
  };
}

const stageOf = (table, key, name) => {
  if (!Object.hasOwn(table, key)) throw new Error(`bus: ${name} is at no stage ${key}`);
  return table[key];
};
const fnOf = (steps, name, side) => {
  const f = steps[name]?.[side];
  if (typeof f !== 'function') throw new Error(`bus: ${name} has no ${side} step`);
  return f;
};

/**
 * The bus declared by a list of `{ name, hello?, frame? }` (window/registry.js BUS: the stage keys of HELLO/FRAME) and the steps `{ [name]: { hello?, frame? } }`.
 * A declared side without its step, a step no declaration names, an unknown stage, or a declaration with no stage throws.
 */
export function busFrom(units, steps) {
  const bus = makeBus(), used = new Set();
  /** @param {any} u @param {'hello' | 'frame'} side @param {Record<string, number>} table @returns {[number, Function]} */
  const take = (u, side, table) => {
    if (used.has(`${u.name}.${side}`)) throw new Error(`bus: ${u.name}.${side} is declared twice`);
    used.add(`${u.name}.${side}`);
    return [stageOf(table, u[side], u.name), fnOf(steps, u.name, side)];
  };
  for (const u of units) {
    const spec = /** @type {{ hello?: [number, Function], frame?: [number, Function] }} */ ({});
    if (u.hello !== undefined) spec.hello = take(u, 'hello', HELLO);
    if (u.frame !== undefined) spec.frame = take(u, 'frame', FRAME);
    if (!spec.hello && !spec.frame) throw new Error(`bus: ${u.name} declares no stage`);
    bus.add(u.name, spec);
  }
  for (const name of Object.keys(steps)) {
    if (!Object.keys(steps[name]).length) throw new Error(`bus: steps.${name} is empty (no hello or frame step)`);
    for (const side of Object.keys(steps[name])) if (!used.has(`${name}.${side}`)) throw new Error(`bus: ${name}.${side} is not declared`);
  }
  return bus;
}
