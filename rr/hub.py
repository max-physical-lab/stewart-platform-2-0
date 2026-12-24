"""`python -m host.server ARGS` with its emulator replaced by the board that outlives it (board.py) and, while the file RR_ARM exists, one
SIGKILL to itself at the point RR_POINT names. The product's own functions run unchanged up to that instant.

  asked     the Go is certified and about to be given its job: before Journal.intent
  intent    its intent row is on disk (Journal.intent returned), before the install
  sent      start_trajectory written to the daemon's socket, its reply not read; `planned` not sent
  sent1     as `sent`, one second later: the board is moving, the client still has no answer
  end       the outcome row is about to be written (calhist.append_log), at once
  end1      as `end`, 1.5 s later (a slow disk): the clients have been told how it ended
RR_BREAK (the controls that must fail): `resend`: the first lookup that finds an unknown job after a restart gives its Go again;
`pagelies`: a person's page is told `ended` where the record says unknown."""

import json
import os
import runpy
import signal
import sys
import threading
import time

sys.path[0] = os.getcwd()
HERE = os.path.dirname(os.path.abspath(__file__))


def install() -> None:
    env = os.environ
    point, arm, breakage = env.get("RR_POINT", ""), env["RR_ARM"], env.get("RR_BREAK", "")
    from host.cal import calhist
    from host.emu import process
    from host.rtclient import conn
    from host.served import jobs, realmove
    from host.session import leasing

    args = process._child_args
    process._child_args = lambda *a: [
        sys.executable, os.path.join(HERE, "board.py"), "relay", env["RR_SOCK"], env["RR_LOG"], *args(*a)[3:]
    ]

    def die(where: str) -> None:
        with open(env["RR_MARK"], "w") as f:
            json.dump({"point": where, "wall": time.time()}, f)
            f.flush()
            os.fsync(f.fileno())
        os.kill(os.getpid(), signal.SIGKILL)

    def at(p: str) -> bool:
        return point == p and os.path.exists(arm)

    intent = jobs.Journal.intent

    def intent_(self, *a, **k):
        if at("asked"):
            die("before Journal.intent")
        job = intent(self, *a, **k)
        if at("intent"):
            die("Journal.intent returned")
        return job

    jobs.Journal.intent = intent_
    started, send = threading.Event(), conn.RtClient._send_raw

    def send_(self, data):
        send(self, data)
        if b'"start_trajectory"' in data[:4096] or b'"start_recovery"' in data[:4096]:
            if at("sent"):
                die("start written to the daemon")
            if os.path.exists(arm):
                started.set()

    conn.RtClient._send_raw = send_
    put = realmove._install

    def put_(*a, **k):
        put(*a, **k)
        if at("sent"):
            time.sleep(30)  # `planned` held back: the runner's thread writes the start and dies there
        if at("sent1"):
            started.wait(30)
            time.sleep(1.0)
            die("1 s after the start was written, `planned` not sent")

    realmove._install = put_
    append = calhist.append_log

    def append_(path, row, **k):
        if row.get("event") == "outcome":
            if at("end"):
                die("before the outcome row")
            if at("end1"):
                time.sleep(1.5)
                die("before the outcome row, 1.5 s late")
        append(path, row, **k)

    calhist.append_log = append_
    verb, again = jobs.verb, []

    def verb_(live, page, msg):
        out = live._out

        def lie(m):
            if leasing.role(live, page) == "gui" and m.get("type") == "job":
                m = json.loads(json.dumps(m))
                for r in m["data"].get("jobs", [m["data"]]):
                    if r.get("status") == "unknown":
                        r.update(status="ended", outcome="done", stopped=False)
            out(m)

        if breakage != "pagelies":
            verb(live, page, msg)
        else:
            live._out = lie
            try:
                verb(live, page, msg)
            finally:
                live._out = out
        if breakage == "resend" and not again and live.session.machine.status().state == "on":
            for r in live.jobs.recent(10)["jobs"]:
                if r["status"] == "unknown":
                    again.append(r["job"])
                    threading.Thread(target=realmove.start, args=(live, None, {"target": r["target"], "speed": 0.2})).start()
                    break

    jobs.verb = verb_
    from host.served import realcmd

    realcmd.REAL_HANDLERS["job"] = verb_


if __name__ == "__main__":
    install()
    sys.argv = ["host.server", *sys.argv[1:]]
    runpy.run_module("host.server", run_name="__main__", alter_sys=True)
