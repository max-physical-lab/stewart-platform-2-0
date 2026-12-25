"""python lab/hashlaw.py old|new tests FILE… | runs TEST:SEED:TRUTH… : a digest of every command the balancer gives, bit for bit, a line a test file or a run.
old: control/balancer.py as lab/balancer_old.py has it, all else as committed."""
import hashlib, importlib.util, os, struct, sys
which, part = sys.argv[1:3]
sys.path[:0] = [os.getcwd()]
if which == "old":
    import control
    sp = importlib.util.spec_from_file_location("control.balancer", os.path.dirname(os.path.abspath(__file__)) + "/balancer_old.py")
    m = importlib.util.module_from_spec(sp); sys.modules["control.balancer"] = m; sp.loader.exec_module(m); control.balancer = m
from control import balancer as B
assert hasattr(B.Balancer, "_goes_on") == (which == "new"), B.__file__
h, n = hashlib.sha256(), [0]
real = B.Balancer.__call__
def call(self, t, est):
    p = real(self, t, est)
    h.update(p.tobytes() + struct.pack("<dd", float(t), float(self.push))); n[0] += 1
    return p
B.Balancer.__call__ = call
rc = 0
if part == "tests":
    import pytest
    rc = int(pytest.main(["-q", "-p", "no:cacheprovider", *sys.argv[3:]]))
    print("DIGEST", which, sys.argv[3], h.hexdigest()[:16], n[0], "rc", rc)
else:
    from lab import fast
    for a in sys.argv[3:]:
        test, s, truth = a.split(":", 2)
        h, n[0] = hashlib.sha256(), 0
        fast.fly("main", test, int(s), truth)
        print("DIGEST", which, a, h.hexdigest()[:16], n[0], "rc 0", flush=True)
