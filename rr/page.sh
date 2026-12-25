#!/bin/sh
# page.sh POINT…: the real page. A Chrome is looked for, then fetched (playwright's own), then the cases, two at a time.
export PYTHONPATH="$PWD" SP2_NO_JOBDESK='cloud session: no jobdesk'
{ which google-chrome chromium chromium-browser google-chrome-stable; ls -d ~/.cache/ms-playwright/* /opt/* /ms-playwright/* 2>/dev/null; nproc; free -m; node --version; } > "$OUT/probe.txt" 2>&1
c=$(which google-chrome chromium chromium-browser google-chrome-stable 2>/dev/null | head -1)
[ -n "$c" ] || c=$(ls -d ~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome /opt/pw-browsers/chromium-*/chrome-linux*/chrome /ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | tail -1)
[ -n "$c" ] || { timeout 120 npx playwright-core install --with-deps chromium-headless-shell chromium >> "$OUT/probe.txt" 2>&1; c=$(find ~/.cache/ms-playwright -name chrome -o -name headless_shell -o -name chrome-headless-shell 2>/dev/null | head -1); }
echo "chrome: $c" >> "$OUT/probe.txt"; [ -n "$c" ] || exit 0
export RR_CHROME="$c"
printf '%s\n' "$@" | xargs -P2 -I{} sh -c 'timeout 200 uv run --frozen python rr/page_case.py {} "$OUT/page-{}" > "$OUT/page-{}.txt" 2>&1; echo "rc $?" >> "$OUT/page-{}.txt"'
exit 0
