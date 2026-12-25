"""Throw-away (test-value study): a pytest plugin that runs the tests of ONE collected file many times, each time in a forked child that
starts from the state right after collection. TV_JOB names a JSON file:

    {mode: "cov"}                                each test alone in its own child; per test: outcome, seconds, product lines
    {mode: "mut", runs: [{id, tests, limits}]}   per run: the fault `id` put into the child's functions, then `tests` (names within the file)

Results are appended to TV_OUT, one JSON a line. After TV_DEADLINE (unix s) no new child starts: the runs left are written as undone."""
import base64
import ctypes
import gc
import json
import os
import select
import signal
import sys
import time
import types
import zlib

import pytest

import tv_hook

ROOT = os.environ["TV_ROOT"]
JOB = json.load(open(os.environ["TV_JOB"]))
OUT = os.environ["TV_OUT"]
DEADLINE = float(os.environ["TV_DEADLINE"])
WORK = os.environ["TV_WORK"]  # an existing folder of this process alone
FAULTS = json.load(open(os.environ["TV_FAULTS"])) if JOB["mode"] == "mut" else {}
IMPORTED: set = set()  # the lines run up to the end of the collection
MON, TOOL = sys.monitoring, 4


def put(d):
    fd = os.open(OUT, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    os.write(fd, (json.dumps(d, separators=(",", ":")) + "\n").encode())
    os.close(fd)


def watch(into):
    n = len(ROOT)

    def on(code, line):
        f = code.co_filename
        if f.startswith(ROOT) and "/.venv/" not in f and "/tests/" not in f and "/tv/" not in f:
            into.add((f[n:], line))
        return MON.DISABLE

    MON.register_callback(TOOL, MON.events.LINE, on)


if JOB["mode"] == "cov":
    MON.use_tool_id(TOOL, "tv")
    watch(IMPORTED)
    MON.set_events(TOOL, MON.events.LINE)


def packed(lines):
    by: dict = {}
    for f, n in list(lines):
        by.setdefault(f, []).append(n)
    return {f: base64.b64encode(zlib.compress(bits(v), 9)).decode() for f, v in by.items()}


def bits(ns):
    b = bytearray(max(ns) // 8 + 1)
    for n in ns:
        b[n >> 3] |= 1 << (n & 7)
    return bytes(b)


def sources(f):
    """{file: its source with the fault in}"""
    out = {}
    for e in f["edits"]:  # (the last place in a file first)
        s = out.get(e["file"]) or open(os.path.join(ROOT, e["file"]), encoding="utf-8").read()
        out[e["file"]] = s[: e["a"]] + e["new"] + s[e["b"]:]
    return out


def same(a, b):
    """Two code objects do the same: everything but the line table."""
    return (
        a.co_code == b.co_code and a.co_names == b.co_names and a.co_varnames == b.co_varnames and a.co_freevars == b.co_freevars
        and a.co_cellvars == b.co_cellvars and a.co_flags == b.co_flags and a.co_exceptiontable == b.co_exceptiontable
        and a.co_argcount == b.co_argcount and a.co_kwonlyargcount == b.co_kwonlyargcount and len(a.co_consts) == len(b.co_consts)
        and all(
            same(x, y) if isinstance(x, types.CodeType) and isinstance(y, types.CodeType) else type(x) is type(y) and repr(x) == repr(y)
            for x, y in zip(a.co_consts, b.co_consts, strict=True)
        )
    )


def differing(a, b, out):
    """[(old, new)] of the functions' code that differs, outermost first. False: something outside functions differs."""
    if not isinstance(a, types.CodeType):
        return True
    ka = [c for c in a.co_consts if isinstance(c, types.CodeType)]
    kb = [c for c in b.co_consts if isinstance(c, types.CodeType)]
    if same(a, b):
        return True
    if a.co_flags & 0x2:  # CO_NEWLOCALS: a function
        out.append((a, b))
        if len(ka) == len(kb):
            for x, y in zip(ka, kb, strict=True):
                differing(x, y, out)
        return True
    if len(ka) != len(kb):
        return False
    sa, sb = a.replace(co_consts=tuple(c for c in a.co_consts if c not in ka)), b.replace(co_consts=tuple(c for c in b.co_consts if c not in kb))
    if not same(sa, sb):
        return False
    return all([differing(x, y, out) for x, y in zip(ka, kb, strict=True)])


def functions():
    """{(file, qualname, first line): [function]} of the product's functions alive now."""
    by: dict = {}
    for o in gc.get_objects():
        if type(o) is types.FunctionType:
            c = o.__code__
            if c.co_filename.startswith(ROOT) and "/.venv/" not in c.co_filename:
                by.setdefault((os.path.realpath(c.co_filename), c.co_qualname, c.co_firstlineno), []).append(o)
    return by


def install(f, known):
    """The fault into this process and, by the environment, into every Python it starts."""
    srcs, pairs = sources(f), []
    for name, src in srcs.items():
        path = os.path.join(ROOT, name)
        old = compile(open(path, encoding="utf-8").read(), path, "exec", dont_inherit=True)
        got: list = []
        if not differing(old, compile(src, path, "exec", dont_inherit=True), got):
            raise RuntimeError("the fault is outside functions")
        pairs += [(path, *p) for p in got]
    for path, a, b in pairs:
        for fn in known.get((path, a.co_qualname, a.co_firstlineno), []):
            fn.__code__ = b
    p = os.path.join(WORK, "fault.json")
    with open(p, "w") as h:
        json.dump(srcs, h)
    os.environ["TV_FAULT"] = p
    tv_hook.fault(p)


def orphans():
    import psutil

    for p in psutil.Process().children(recursive=True):
        try:
            p.kill()
        except psutil.Error:
            pass
    try:
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass
    except ChildProcessError:
        pass


class Plug:
    def __init__(self):
        self.reports = []

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_logreport(self, report):
        self.reports.append(report)

    def verdict(self):
        """p(assed), s(kipped), f(ailed: the call), e(rror: a fixture), t(oo long), and the first words of a failure."""
        why = ""
        out = "p"
        for r in self.reports:
            if r.failed:
                out = "f" if r.when == "call" else "e"
                line = getattr(getattr(r.longrepr, "reprcrash", None), "message", None) or str(r.longrepr)
                why = line.strip().splitlines()[0][:160] if line.strip() else ""
                if "Timeout" in why:
                    out = "t"
                break
            if r.skipped and not hasattr(r, "wasxfail"):
                out = "s"
        return out, why

    def child(self, items, k, wire, before):
        os.setsid()
        base = os.path.join(WORK, f"c{k}")
        for name in ("state", "tmp"):
            os.makedirs(os.path.join(base, name))
        os.environ["SP2_STATE_DIR"] = os.path.join(base, "state")
        os.environ["SP2_PRODUCT_CACHE"] = os.path.join(base, "state", "products")
        from pathlib import Path

        items[0].config._tmp_path_factory._basetemp = Path(base, "tmp").resolve()
        before()
        for n, item in enumerate(items):
            os.write(wire, b"%d\n" % n)
            self.reports = []
            t0 = time.monotonic()
            item.config.hook.pytest_runtest_protocol(item=item, nextitem=items[n + 1] if n + 1 < len(items) else None)
            yield n, item, *self.verdict(), round(time.monotonic() - t0, 3)

    def fork(self, items, limits, k, before, tell, after=lambda: None):
        """Runs `items` in one child after `before()`; tell(n, item, verdict, why, seconds) runs there. Returns how many were done or hung."""
        r, w = os.pipe()
        pid = os.fork()
        if not pid:
            os.close(r)
            try:
                for got in self.child(items, k, w, before):
                    tell(*got)
                after()
            except BaseException as err:
                put({"child": repr(err)[:300]})
            os._exit(0)
        os.close(w)
        now, end, hung = -1, time.monotonic() + 60, False
        while True:
            ready, _, _ = select.select([r], [], [], 0.5)
            if ready:
                got = os.read(r, 4096)
                if not got:
                    break
                now = int(got.split()[-1])
                end = time.monotonic() + limits[now] + 20
            elif time.monotonic() > end:
                hung = True
                break
            elif os.waitpid(pid, os.WNOHANG)[0]:
                pid = 0
                break
        if pid:
            if hung:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            t0 = time.monotonic()
            while not os.waitpid(pid, os.WNOHANG)[0]:
                if time.monotonic() - t0 > 20:
                    os.kill(pid, signal.SIGKILL)
                time.sleep(0.01)
        os.close(r)
        orphans()
        import shutil

        shutil.rmtree(os.path.join(WORK, f"c{k}"), ignore_errors=True)
        return now, hung

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtestloop(self, session):
        if session.testsfailed:
            put({"collect": "error"})
            return None
        if sys.platform == "linux":
            ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)  # PR_SET_CHILD_SUBREAPER: what a child leaves behind is ended here
        session.config._tmp_path_factory.getbasetemp()
        items = session.items
        (self.cov if JOB["mode"] == "cov" else self.mut)(items)
        return True

    def cov(self, items):
        put({"import": packed(IMPORTED), "items": [i.nodeid.partition("::")[2] for i in items]})
        for k, item in enumerate(items):
            name = item.nodeid.partition("::")[2]
            if JOB.get("only") is not None and name not in JOB["only"]:
                continue
            if time.time() > DEADLINE:
                put({"t": name, "r": "undone"})
                continue
            mine: set = set()
            prefix = os.path.join(WORK, f"l{k}")

            def before(mine=mine, prefix=prefix):
                watch(mine)
                MON.restart_events()
                os.environ["TV_LINES"] = prefix

            last: list = []

            def after(mine=mine, prefix=prefix, last=last):
                """At the end of the child: teardown and its processes are over."""
                import glob

                kids = set()
                for p in glob.glob(prefix + ".*"):
                    for line in open(p):
                        f, _, n = line.strip().rpartition(":")
                        if n.isdigit():
                            kids.add((f, int(n)))
                    os.unlink(p)
                put(last[0] | {"lines": packed(mine), "kids": packed(kids - mine)})

            def tell(n, item, v, why, s, last=last, name=name):
                setup = sum(r.duration for r in self.reports if r.when == "setup")
                last.append({"t": name, "r": v, "s": s, "su": round(setup, 3)} | ({"why": why} if why else {}))

            _, hung = self.fork([item], [JOB.get("limit", 200)], k, before, tell, after)
            if hung:
                put({"t": name, "r": "h", "s": JOB.get("limit", 200)})

    def warm(self, items):
        """The tests of this job once without a fault, in a child that says which modules they import on the way; those are then imported here,
        so that no later child pays for them (the caches the tests fill stay the child's own)."""
        names = {t for run in JOB["runs"] for t in run["tests"]}
        limit = {t: s for run in JOB["runs"] for t, s in zip(run["tests"], run["limits"], strict=True)}
        todo = [i for i in items if i.nodeid.partition("::")[2] in names]
        if not todo or os.environ.get("TV_FAULT"):
            return
        before, said = set(sys.modules), os.path.join(WORK, "modules")

        def tell(n, item, v, why, s):
            put({"m": "warm", "t": item.nodeid.partition("::")[2], "r": v, "s": s} | ({"why": why} if why else {}))

        def after():
            with open(said, "w") as h:
                json.dump([m for m in sys.modules if m not in before and not m.startswith(("tests.test_", "__"))], h)

        self.fork(todo, [limit[i.nodeid.partition("::")[2]] for i in todo], "warm", lambda: None, tell, after)
        if os.path.exists(said):
            import importlib

            for m in json.load(open(said)):
                try:
                    importlib.import_module(m)
                except Exception:  # noqa: S112 - one that only the test itself could import
                    continue

    def mut(self, items):
        by = {i.nodeid.partition("::")[2]: i for i in items}
        self.warm(items)
        known = functions()
        gc.collect()
        gc.freeze()
        for k, run in enumerate(JOB["runs"]):
            todo = [i for i in items if i.nodeid.partition("::")[2] in set(run["tests"])]
            if missing := set(run["tests"]) - set(by):
                put({"m": run["id"], "missing": sorted(missing)})
            limit = dict(zip(run["tests"], run["limits"], strict=True))
            if time.time() > DEADLINE:
                put({"m": run["id"], "undone": True})
                continue
            f = FAULTS.get(run["id"])
            part = 0
            while todo:
                limits = [limit[i.nodeid.partition("::")[2]] for i in todo]
                for i, s in zip(todo, limits, strict=True):
                    i.own_markers = [m for m in i.own_markers if m.name != "timeout"]
                    i.add_marker(pytest.mark.timeout(s, method="signal"), append=False)

                def before(f=f, run=run):
                    if f and not os.environ.get("TV_FAULT"):
                        install(f, known)

                def tell(n, item, v, why, s, run=run):
                    put({"m": run["id"], "t": item.nodeid.partition("::")[2], "r": v, "s": s} | ({"why": why} if why else {}))

                now, hung = self.fork(todo, limits, f"{k}-{part}", before, tell)
                if not hung:
                    break
                put({"m": run["id"], "t": todo[max(now, 0)].nodeid.partition("::")[2], "r": "h", "s": limits[max(now, 0)] + 20})
                todo, part = todo[max(now, 0) + 1:], part + 1
            put({"m": run["id"], "done": True})


def pytest_configure(config):
    config.pluginmanager.register(Plug(), "tv")
