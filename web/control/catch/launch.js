// Size: 18 lines, under the 150 target: the Pitcher's launch rows, pure: the first value a mode takes when it is chosen, and which
// launch slider shows for the shot (the card's draw() writes them). A terminal value is the host's own, so no slider takes it.

// the value a mode starts at for a shot of this height (mm): the card sets it when the mode is picked
export function firstValue(by, height) {
  if (by === 'apex')
    return Math.round(height + 1000);
  if (by === 'speed')
    return 8;
  if (by === 'elevation')
    return height > 1000 ? -20 : 15;
  return by === 'time' ? 0.8 : 0;
}

// shot: { by, value }; modes: the modes the host's launch table gives (one row each). Returns one entry per mode.
export function launchVisibility(shot, modes) {
  return modes.map((mode) => {
    const current = mode === shot.by;
    return { mode, hidden: !current || shot.value === 'terminal', write: current && shot.value !== 'terminal' };
  });
}
