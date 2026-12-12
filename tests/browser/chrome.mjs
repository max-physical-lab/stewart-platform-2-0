// The system Chrome the browser checks drive (playwright-core downloads none). No Chrome here: nothing to test (SKIP, exit 0). A Chrome that is
// here and does not start is a failure (#723): a crash at launch also says "Failed to launch".
import { chromium } from 'playwright-core';

export const noChrome = (message) => /Executable doesn't exist|Chromium distribution '[^']*' is not found/.test(message);

export async function systemChrome(check) {
  try { return await chromium.launch({ channel: 'chrome', headless: true }); }
  catch (e) {
    const msg = String(e?.message ?? e).split('\n')[0];
    if (noChrome(msg)) { console.log(`SKIP ${check}: no system Chrome (${msg})`); process.exit(0); }
    console.error(`FAIL ${check}: Chrome failed to launch: ${msg}`);
    process.exit(1);
  }
}
