// The one builder of the host's command messages (a verb's row in hello.verbs): a message is built from its row: the args the row declares,
// each checked against the bounds the row publishes (hello.verbs[].bounds) and filled from its defaults (hello.verbs[].defaults, and the
// valueDefaults of one enum value: the Balance trial's seconds). The page keeps no copy of the host's ranges: a change to
// host/contract/verbtable.py reaches every card. Pure: no DOM. Sent only through proto/cmd.js (cmd.run).

const verbs = { rows: [] };
/** hello.verbs: the rows on this machine (the page reads them at every hello). */
export function setVerbs(list) {
  verbs.rows = Array.isArray(list) ? list : [];
}
/** The row of (type, action) on this machine, or null (a verb not on this kind or rig). */
export function rowOf(type, action = null) {
  return verbs.rows.find((v) => v.type === type && (v.action ?? null) === action) ?? null;
}
/** Whether the page has its verb rows yet (the first hello has come): before it, nothing can be built. */
export function haveRows() {
  return verbs.rows.length > 0;
}
/** A row's bound for one arg (hello.verbs[].bounds), or undefined (no row, or the arg is unbounded). */
export function rowBounds(row, key) {
  return row?.bounds?.[key];
}
/** A row's default for one arg (hello.verbs[].defaults), or undefined. */
export function rowDefault(row, key) {
  return row?.defaults?.[key];
}

const finite = (x) => typeof x === 'number' && Number.isFinite(x);

// JSON.stringify writes NaN and ±Infinity as null: a non-finite number anywhere in a value is refused, not sent (an open row: nested too)
function refuseNonFinite(v, where) {
  if (typeof v === 'number') {
    if (!Number.isFinite(v))
    throw new RangeError(`${where} is ${v}, not a finite number`);
    return;
  }
  if (Array.isArray(v))
    v.forEach((x) => refuseNonFinite(x, where));
  else if (v && typeof v === 'object')
    for (const x of Object.values(v))
    refuseNonFinite(x, where);
}

// a default that holds for one value of an enum arg (hello.verbs valueDefaults: {mode: {balance: {secs: 20}}}): another value sends no such arg
const valueDefault = (row, values, key) => {
  for (const [enumArg, byValue] of Object.entries(row.valueDefaults ?? {})) {
    const d = byValue[values[enumArg]]?.[key];
    if (d !== undefined)
      return d;
  }
  return undefined;
};

/**
 * The message of `row` with `values` (by arg name). An arg the row does not declare is not sent. A null is not given: an optional one not
 * given (and no default, no value default) is left out, a required one is a RangeError (a null default counts the same). A bounded arg's value (a number, or a list of them) must lie in its
 * bounds: RangeError, as the host would refuse it.
 */
export function verbMsg(row, values = {}) {
  if (!row)
    throw new RangeError('not on this machine');
  const name0 = row.action ? `${row.type}.${row.action}` : row.type;
  const msg = { type: row.type, ...(row.action ? { action: row.action } : {}) };
  for (const decl of Object.keys(row.args ?? {}))
    addArg(msg, row, values, decl, name0);
  addOpenFields(msg, row, values, name0);
  return msg;
}

// one declared arg (`key` or `key?`): its value, else its default; an optional one with none is left out
function addArg(msg, row, values, decl, name0) {
  const key = decl.replace(/\?$/, '');
  const optional = decl.endsWith('?');
  const v = values[key] ?? row.defaults?.[key] ?? valueDefault(row, values, key);
  if (v === undefined || v === null) {
    if (optional)
      return;
    throw new RangeError(`${name0}: ${key} is needed`);
  }
  checkBounds(row.bounds?.[key], name0, key, v);
  refuseNonFinite(v, `${name0}: ${key}`);
  msg[key] = v;
}

// a bounded arg's value, or each of a list: finite and within [lo, hi] (the row's bounds, as the host would check)
function checkBounds(b, name0, key, v) {
  if (!b)
    return;
  for (const x of Array.isArray(v) ? v : [v]) {
    if (!finite(x) || x < b[0] || x > b[1])
      throw new RangeError(`${name0}: ${key} ${b[0]}..${b[1]}, not ${x}`);
  }
}

// an open row (a sim world's): the fields beyond its args are the world's, as the page gives them (host/world/disturb.py, host/world/pitch.py)
// a null here is refused, not sent: the host reads each field as given (host/world/kinds.py resolve: a null is no number, and
// its check refuses it), so an absent field is left out and a null one says so on the page
function addOpenFields(msg, row, values, name0) {
  if (!row.open)
    return;
  for (const [k, v] of Object.entries(values)) {
    if (v === undefined || k in msg || k === 'type' || k === 'action')
      continue;
    if (v === null)
      throw new RangeError(`${name0}: ${k} is null (leave the field out, or give it a value)`);
    refuseNonFinite(v, `${name0}: ${k}`);
    msg[k] = v;
  }
}


/** Whether the host has the verb (type, action) on this machine: its live row (the page reads the rows at every hello, and
 * build() seeds the first hello's, so the rows are never a snapshot of another machine's). The hello is the callers' context:
 * by the bus order (window/registry.js) every hello step that asks runs after the verbs step set this hello's rows. */
export const has = (_hello, type, action = null) => rowOf(type, action);
