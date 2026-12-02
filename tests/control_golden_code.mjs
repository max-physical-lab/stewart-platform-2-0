// Code-only views of the page's sources, for the golden table's checks: a needle is found in code, never in a comment (a
// commented-out call must not satisfy a pin). Comments are blanked with their line breaks kept, so a line number still means
// the same line. The rule is the common one: `/* */` anywhere, `//` after whitespace or at a line start (a URL's `://` is kept).
import { readFileSync, readdirSync } from 'node:fs';

export const CONTROL = new URL('../web/control/', import.meta.url);

export function codeOf(src) {
  const noBlocks = src.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '));
  return noBlocks.split('\n').map((line) => line.replace(/(^|\s)\/\/.*$/, '$1')).join('\n');
}

export const codeFile = (rel) => codeOf(readFileSync(new URL(rel, CONTROL), 'utf8'));

// every .js file under web/control, as paths relative to it (sorted)
export const controlFiles = () => readdirSync(CONTROL, { recursive: true }).filter((f) => f.endsWith('.js')).sort();

// the code lines of a file that hold `needle`: 1-based numbers, and the text
export function hits(rel, needle) {
  return codeFile(rel).split('\n').map((text, i) => ({ n: i + 1, text })).filter((l) => l.text.includes(needle));
}
