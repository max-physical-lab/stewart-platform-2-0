// A page follows its host's build by itself (web/shared/fresh.js): it leaves once when the host its line is on runs another build than
// the one stamped into the page, and never on the same build, a host that does not answer, or no stamp.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { freshAt, keepFresh, loadedBuild, pageAt } from '../web/shared/fresh.js';

/** a page of build `loaded` whose host gives `answers` in turn (an Error: it does not answer) */
function page(loaded, answers) {
  const went = [], asked = [];
  let tick = null;
  keepFresh({
    loaded, go: (o) => went.push(o), every: (f) => { tick = f; },
    get: async (url) => {
      asked.push(url);
      const a = answers.shift();
      if (a instanceof Error) throw a;
      return a;
    },
  });
  return { went, asked, tick: () => tick?.() };
}

test('the same build stays; a restart that does not answer is asked again; the new build is loaded, once', async () => {
  const p = page('a', [{ build: 'a' }, new Error('refused'), { build: 'a' }, { build: 'b' }, { build: 'b' }]);
  await p.tick(); await p.tick(); await p.tick();
  assert.deepEqual(p.went, []);
  await p.tick(); await p.tick();
  assert.deepEqual(p.went, ['']);
});

test('a host older than this page (it names no build) is another build', async () => {
  const p = page('a', [{ sha: 'x' }]);
  await p.tick();
  assert.deepEqual(p.went, ['']);
});

test('a page with no stamp asks nothing', async () => {
  const p = page(null, [{ build: 'b' }]);
  await p.tick();
  assert.deepEqual([p.asked, p.went], [[], []]);
});

test('the build that counts is that of the hub the line is on; an answer from the hub it just left is dropped', async (t) => {
  t.after(() => freshAt(() => ''));
  let at = 'http://h:8731';
  freshAt(() => at);
  const p = page('a', [{ build: 'b' }]);
  await p.tick();
  assert.deepEqual([p.asked, p.went], [['http://h:8731/api/deploy'], ['http://h:8731']]);
  const q = page('a', [{ build: 'b' }]);
  const asked = q.tick();
  at = '';
  await asked;
  assert.deepEqual(q.went, []);
});

test("the other hub's page is this address there, without ?hub=, the rest kept", () => {
  assert.equal(pageAt('http://h:8730/control.html?hub=8731&x=1#k', 'http://h:8731'), 'http://h:8731/control.html?x=1#k');
});

test('the stamp is read off the page', () => {
  const doc = (v) => ({ querySelector: () => (v == null ? null : { getAttribute: () => v }) });
  assert.deepEqual([loadedBuild(doc('a')), loadedBuild(doc('')), loadedBuild(doc(null))], ['a', null, null]);
});

test('every page follows, by a script of its own ahead of its code', () => {
  const pages = readdirSync(new URL('../web/', import.meta.url)).filter((f) => f.endsWith('.html'));
  assert.ok(pages.length >= 4);
  for (const f of pages) {
    const src = [...readFileSync(new URL(`../web/${f}`, import.meta.url), 'utf8').matchAll(/<script type="module" src="([^"]+)"/g)].map((m) => m[1]);
    assert.equal(src[0], './shared/fresh.js', f);
    assert.ok(src.length > 1, f);
  }
});
