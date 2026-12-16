// Size: 10 lines, under the 150 target: which throw the die (🎲) makes, pure. A verified envelope with its drops is rolled by the host
// (Balance's Monte Carlo draws, host/world/world.py); otherwise, with the host's launch table, the page draws a random shot from the
// chosen envelope (throwspec.js randomShot). The card does what the plan says.

// pool: the envelope the select shows ('verified' = Balance's drops); envelope: the host's drop set (or null); launch: the launch table (or null).
export function rollPlan({ pool, envelope, launch }) {
  if (pool === 'verified' && envelope)
    return { how: 'host' };
  if (launch)
    return { how: 'random', envelope: pool === 'verified' ? 'drops1' : pool };
  return { how: 'none' };
}
