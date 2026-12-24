"""A hub on the emulator with camd's real ball head: a Balance whose camd stands still for 1 s in its middle (SIGSTOP, then SIGCONT: REAL 12-25), then a look and
a Balance after it, on the same hub. Prints what the hub says at each point."""

import json, os, signal, subprocess, sys, tempfile, time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
state = tempfile.mkdtemp(prefix="cl-", dir="/tmp")
port = "8793"
env = {**os.environ, "SP2_STATE_DIR": state, "PYTHONPATH": str(root)}
log = open(f"{state}/hub.txt", "w")


def go(*a, **k):
    return subprocess.Popen([sys.executable, *a], cwd=root, env=env, start_new_session=True, **k)


def c(*a, t=90):
    r = subprocess.run(
        [sys.executable, "-m", "host.client", "--hub", f"emu:{port}", "--timeout", str(t), *a],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"raw": (r.stdout + r.stderr)[-1500:]}


def cam():
    r = c("readiness", "balance")
    return json.dumps(r)[:600]


def short(x, n=500):
    return json.dumps(x)[:n]


procs = []
try:
    camd = go(".e2e/fakecamd.py", stdout=subprocess.PIPE, stderr=log, text=True)
    procs.append(camd)
    print("camd:", camd.stdout.readline().strip())
    hub = go(
        "-m",
        "host.server",
        port,
        "--machine",
        "emu",
        "--booted",
        "--camera",
        "camd",
        "--stage-max",
        "S2",
        "--log",
        f"{state}/link.jsonl",
        stdout=log,
        stderr=log,
    )
    procs.append(hub)
    end = time.monotonic() + 120
    while time.monotonic() < end and not c("hello", t=5).get("ok"):
        time.sleep(1)
    print("enable:", short(c("power", "enable"), 300))
    print("look before:", short(c("sense").get("result", {})))
    for n, stop in ((1, sys.argv[1] == "lose"), (2, False)):
        print(f"--- balance {n}")
        t = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "host.client",
                "--hub",
                f"emu:{port}",
                "--timeout",
                "120",
                "mode",
                "balance",
                "--secs",
                "14",
            ],
            cwd=root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        end = time.monotonic() + 100
        while time.monotonic() < end and t.poll() is None:
            f = c("frame", t=10)
            s = json.dumps(f)
            if '"mode": "balance"' in s:
                break
            time.sleep(0.2)
        time.sleep(3)
        if stop:
            os.kill(camd.pid, signal.SIGSTOP)
            time.sleep(1.0)
            os.kill(camd.pid, signal.SIGCONT)
            time.sleep(1.0)
            print("ready 1.5 s after the loss:", cam())
            print("look meanwhile:", short(c("sense")))
        print("balance ended:", t.communicate(timeout=120)[0][-1200:])
        print("ready after:", cam())
        print("look after:", short(c("sense")))
        st = c("status")
        found = [None]

        def dig(x):
            if isinstance(x, dict):
                if "opened" in x and "phase" in x:
                    found[0] = {
                        k: x.get(k) for k in ("opened", "phase", "wants", "frames", "found", "error", "state", "fault")
                    }
                for v in x.values():
                    dig(v)

        dig(st)
        print("the camera's own count:", found[0])
    print("--- the hub's rows")
    for l in open(f"{state}/link.jsonl"):
        if any(k in l for k in ('"camera_fault"', '"watchdog_hold"', '"mode": "balance"')):
            print(l.strip()[:400])
finally:
    for p in procs:
        try:
            os.killpg(p.pid, 9)
        except OSError:
            pass
    print(open(f"{state}/hub.txt").read()[-2500:])
