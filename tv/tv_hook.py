"""Throw-away (test-value study). Installed into the venv's site-packages with a .pth: every Python of the venv loads it. Idle unless
TV_LINES (a path prefix: the product lines this process runs are appended to <prefix>.<pid>) or TV_FAULT (a JSON file {file, src}: the module of
that file is compiled from src) is set."""
import os
import sys

ROOT = os.environ.get("TV_ROOT", "")


def lines(prefix):
    mon, tool = sys.monitoring, 4
    fd = os.open(f"{prefix}.{os.getpid()}", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    n = len(ROOT)

    def on(code, line):
        f = code.co_filename
        if f.startswith(ROOT) and "/.venv/" not in f and "/tests/" not in f and "/tv/" not in f:
            os.write(fd, f"{f[n:]}:{line}\n".encode())
        return mon.DISABLE

    mon.use_tool_id(tool, "tv")
    mon.register_callback(tool, mon.events.LINE, on)
    mon.set_events(tool, mon.events.LINE)


def fault(path):
    import json
    from importlib.machinery import SourceFileLoader

    with open(path) as f:
        d = json.load(f)
    target, src, get = os.path.join(ROOT, d["file"]), d["src"], SourceFileLoader.get_code

    def get_code(self, name):
        if os.path.realpath(self.path) == target:
            return compile(src, self.path, "exec", dont_inherit=True)
        return get(self, name)

    SourceFileLoader.get_code = get_code


if ROOT:
    if os.environ.get("TV_FAULT"):
        fault(os.environ["TV_FAULT"])
    if os.environ.get("TV_LINES"):
        lines(os.environ["TV_LINES"])
