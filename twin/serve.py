"""Static server for web/ (both pages: index.html for the agent, control.html for the user).

    uv run python -m twin.serve [port]          # default 8710, binds 127.0.0.1

Same as `python -m http.server`, plus `Cache-Control: no-cache`: the browser
revalidates every file (unchanged ones come back as 304), so an edited ES
module or a rebuilt asset is picked up on reload instead of a heuristically
cached copy being reused.
"""
from __future__ import annotations

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


class NoCacheHandler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8710
    handler = partial(NoCacheHandler, directory=str(WEB))
    with ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"serving {WEB} at http://127.0.0.1:{port}/ (control: /control.html)", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
