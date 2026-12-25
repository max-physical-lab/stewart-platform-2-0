"""pytest plugin: which test reads a product source file itself (not by import), and which starts a python process."""
import os, sys
ROOT, SEEN = os.getcwd() + "/", set()
def who():
    if t := os.environ.get("PYTEST_CURRENT_TEST"): return t.split(" (")[0].split("[")[0]
    f = sys._getframe(2)
    while f:
        n = f.f_code.co_filename
        if n.startswith(ROOT + "tests/test_"): return n[len(ROOT):]
        f = f.f_back
    return None
def say(kind, what):
    t = who()
    if t and (t, kind, what) not in SEEN:
        SEEN.add((t, kind, what))
        fd = os.open(os.environ["MUTAUDIT"], os.O_WRONLY | os.O_APPEND | os.O_CREAT); os.write(fd, f"{t}\t{kind}\t{what}\n".encode()); os.close(fd)
def hook(event, args):
    try:
        if event == "open" and isinstance(args[0], (str, os.PathLike)):
            p = os.path.abspath(os.fspath(args[0]))
            if p.startswith(ROOT + "host/") and p.endswith(".py"):
                f = sys._getframe(1)
                while f and not f.f_code.co_filename.startswith("<frozen importlib"): f = f.f_back
                if f is None: say("read", p[len(ROOT):])
        elif event == "subprocess.Popen":
            a = " ".join(map(str, args[1])) if not isinstance(args[1], str) else args[1]
            if "python" in a or a.startswith("uv") or " -m " in a or "sh " in a: say("proc", a.replace("\n", " ")[:160])
    except Exception: pass
sys.addaudithook(hook)
