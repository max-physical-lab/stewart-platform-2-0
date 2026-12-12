// Only a Chrome that is not installed skips the browser checks (chrome.mjs, #723): one that is there and crashes at launch fails them.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { noChrome } from './chrome.mjs';

test('playwright\'s two words for a missing browser skip', () => {
  assert.ok(noChrome("browserType.launch: Chromium distribution 'chrome' is not found at /opt/google/chrome/chrome"));
  assert.ok(noChrome("browserType.launch: Executable doesn't exist at /ms-playwright/chromium/chrome"));
});

test('a Chrome that is there and does not start does not skip', () => {
  for (const msg of ['browserType.launch: Failed to launch: Error: spawn EACCES', 'browserType.launch: Target page, context or browser has been closed',
    'browserType.launch: Unsupported chromium channel "chrome"', 'sandbox_host: file not found']) assert.equal(noChrome(msg), false, msg);
});
