// Import smoke test: every web/**/*.js module is imported once under a minimal DOM / WebSocket fake, so a
// broken import path (a moved module, a typo, a missing export) fails here, not in the browser.
//
// The imports run in a child process (this file with --child): a page's entry point (web/main.js, loader.js)
// starts its async startup on import and runs on into the fake (no WebGL: three's renderer throws), which
// must not fail the run. Only an import that rejects counts: a link error (bad path, missing export) or a
// top-level throw.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readdirSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { test } from 'node:test';

const WEB = fileURLToPath(new URL('../web/', import.meta.url));

function modules(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? (e.name === 'assets' ? [] : modules(join(dir, e.name))) : e.name.endsWith('.js') ? [join(dir, e.name)] : []);
}

// A stand-in for any browser object: every property is another stand-in, calling one returns one.
function stub() {
  const f = function () { return stub(); };
  return new Proxy(f, {
    get: (_, k) => (k === Symbol.toPrimitive ? () => '' : k === 'then' ? undefined : k === 'length' ? 0 : stub()),
    set: () => true,
    apply: () => stub(),
    construct: () => stub(),
  });
}

// A node stand-in for what document.createElement makes: an object (the kit's el() takes it as a node: nodeType is a number), whose
// other properties are stand-ins too.
function nodeStub() {
  return new Proxy({ nodeType: 1 }, { get: (t, k) => (k in t ? t[k] : stub()), set: (t, k, v) => { t[k] = v; return true; } });
}

async function importAll() {
  class FakeWebSocket {
    constructor(url) { this.url = url; this.readyState = 0; }
    send() {}
    close() {}
    addEventListener() {}
  }
  const g = globalThis;
  const define = (k, v) => Object.defineProperty(g, k, { value: v, configurable: true, writable: true });
  define('window', stub());
  // the page's document: createElement makes node stand-ins (the kit's el() builds real nodes from it); the rest are stand-ins
  define('document', new Proxy(stub(), { get: (t, k) => (k === 'createElement' ? () => nodeStub() : stub()) }));
  define('WebSocket', FakeWebSocket);
  define('localStorage', stub());
  define('sessionStorage', stub());
  define('requestAnimationFrame', () => 0);
  define('cancelAnimationFrame', () => {});
  define('ResizeObserver', class { observe() {} disconnect() {} });
  define('location', { href: 'http://localhost/', search: '', hash: '', host: 'localhost', protocol: 'http:', origin: 'http://localhost' });
  define('fetch', () => new Promise(() => {})); // never answers: no module may need a reply to be imported
  define('matchMedia', () => ({ matches: false, addEventListener() {} }));
  process.on('unhandledRejection', () => {}); // the pages' startup, on into the fake: not an import failure
  process.on('uncaughtException', () => {});
  const files = modules(WEB).sort();
  const failed = [];
  for (const f of files) {
    try { await import(pathToFileURL(f).href); } catch (e) { failed.push(`${relative(WEB, f)}: ${e?.message ?? e}`); }
  }
  process.stdout.write(JSON.stringify({ n: files.length, failed }));
  process.exit(0); // timers the pages started would keep it alive
}

if (process.argv[2] === '--child') await importAll();

test('every web module imports', () => {
  const out = execFileSync(process.execPath, [...process.execArgv, fileURLToPath(import.meta.url), '--child'], { encoding: 'utf8', timeout: 60000 });
  const { n, failed } = JSON.parse(out.slice(out.indexOf('{"n"')));
  assert.ok(n > 60, `found only ${n} modules under web/`);
  assert.deepEqual(failed, [], `modules that do not import:\n${failed.join('\n')}`);
});
