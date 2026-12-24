#!/bin/sh
# first look on a cloud machine: is there a browser, do four cases run, the unchanged matrix
{ which google-chrome chromium chromium-browser google-chrome-stable; ls -d ~/.cache/ms-playwright/* /opt/* 2>/dev/null; nproc; free -m; node --version; curl -sI -m 10 https://cdn.playwright.dev | head -3; curl -sI -m 10 https://storage.googleapis.com/chrome-for-testing-public/ | head -3; } > "$OUT/probe.txt" 2>&1
export PYTHONPATH="$PWD" SP2_NO_JOBDESK='cloud session: no jobdesk'
for s in matrix loop ambiguous; do uv run --frozen python rr/$s.py > "$OUT/$s.txt" 2>&1; echo "rc $?" >> "$OUT/$s.txt"; done
sh rr/run.sh "$OUT/moves" none:0 midway:0 sent:0 end:0
