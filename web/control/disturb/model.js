// The Disturb card's arithmetic, no DOM (tests/disturb.test.mjs): the presets' editable fields, the command a preset
// sends, the size a percentage of the host's top, an arrow's length and the verdict. The kinds, their defaults and
// limits are the host's (hello.sim.disturb: host/world/recipes.py: limits per shape and target, massMax); only how a page
// edits them is here.

import { num } from 'hwc/ui/format.js';
import { sigValue } from '../units.js';
import { cmd } from '../proto/cmd.js';

// field: [key, label, unit, min, max, step] per time shape: the UI's slider ranges, a subset of what host/world/profiles.py accepts (the host re-validates)
export const FIELDS = {
  tap: [['ms', 'for', 'ms', 0.5, 20, 0.5]],
  push: [['rise', 'rise', 's', 0, 2, 0.05], ['hold', 'hold', 's', 0, 10, 0.1]],
  sine: [['f', 'freq', 'Hz', 0.2, 50, 0.1], ['T', 'for', 's', 0.5, 20, 0.5]],
  chirp: [['f0', 'from', 'Hz', 0.2, 10, 0.1], ['f1', 'to', 'Hz', 1, 60, 1], ['T', 'over', 's', 2, 40, 1]],
  wind: [['mean', 'mean', '× rms', 0, 5, 0.1], ['lo', 'from', 'Hz', 0.1, 5, 0.1], ['hi', 'to', 'Hz', 1, 30, 0.5],
    ['T', 'for', 's', 1, 30, 1]],
};

// the size's unit, label and range: the host's limit for the shape and target (limits[shape][on]); a mass its own
// (massMax). Null when the host gives no limit for it (a machine without a disturber).
export function sizeRange(k, limits = {}, massMax = 1) {
  if (k.mass !== undefined) return { key: 'mass', label: 'mass', unit: 'kg', min: 0.01, max: massMax, step: 0.01 };
  const top = limits[k.shape]?.[k.on];
  if (!(top > 0)) return null;
  const unit = { force: 'N', torque: 'N·m', base: 'm/s²' }[k.on] + (k.shape === 'tap' ? '·s' : '');
  return { key: 'size', label: k.shape === 'tap' ? 'impulse' : k.shape === 'wind' ? 'gusts rms' : 'size', unit,
    top, min: top / 100, max: top, step: top / 100 };
}

// the size of `pct` (0–100) of the range's top: what the card's cap percentage sends
export const sized = (r, pct) => sigValue(r.top * pct / 100, 3);

// the command for preset `name` (its host defaults `k`) as edited (`edits`: fields set on the card)
export function command(name, k, edits) {
  const fields = { kind: name };
  for (const [key, v] of Object.entries(edits)) if (v !== undefined && v !== k[key]) fields[key] = v;
  return cmd.build('sim', 'disturb', fields);
}

// mm of arrow for a load of `x` in a unit whose top is `top`: 20 mm at nothing, 140 at the top, sqrt between
export const arrowLength = (x, top) => 20 + 120 * Math.sqrt(Math.min(1, Math.abs(x) / top));

// A response's words (host/world/response.py metrics).
export function verdict(m) {
  if (!m) return '';
  const bits = [`peak ${num(m.peakMm, 3)} mm ${num(m.peakDeg, 3)}°`];
  if (m.settle != null) bits.push(`settled ${num(m.settle, 2)} s`);
  bits.push(`torque ${Math.round(100 * (m.load ?? 0))} %${m.saturated ? ' (saturated)' : ''}`);
  if (m.ball !== 'none') bits.push(m.ball === 'fell' ? 'ball fell' : `ball ≤ ${num(m.ballMaxMm)} mm`);
  if (m.fault) bits.push(`trip: ${m.fault}`);
  if (m.inSpace === false) bits.push('left the space');
  else if (m.done && m.survived === null) bits.push('space unknown');
  return bits.join(' · ');
}

export const mark = (m) => (!m?.done ? '…' : m.survived === null ? '?' : m.survived ? '✓' : '✗');

// the result line of a load's response (host/world/disturb.py frame): mark · duration · peak · settle. The duration is a
// series' T, or a ball push's hold (the only load whose frame carries hold; a ball's T is None).
export function resultLine(done) {
  const m = done.metrics;
  const secs = done.T ?? (done.on === 'ball' && done.shape === 'push' ? done.hold : null);
  const text = `${mark(m)} ${secs != null ? `${num(secs, 1)} s` : done.label} · peak ${num(m.peakMm, 2)} mm · ${m.settle != null ? `settled ${num(m.settle, 1)} s` : 'not settled'}`;
  return { text, tone: m.survived === false ? 'bad' : 'ok' };
}

// whether a load acts now: the host's `acting` (every applied event and the weight, host/world/disturb.py acting()). The frame's
// list is the newest few only, so a list says nothing of a Hold cut from it: End loads' lock is this, never the list
export const loadsActing = (d) => d?.acting === true;
