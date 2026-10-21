"""Cloud dashboard: the AWS lane box's busy cores and memory over time, per session. Read-only.

    uv run python tools/clouddash/server.py [port]      # http://127.0.0.1:8720 (preview: cloud-dash)

A poller thread ssh-es to the lane box every POLL s (the box from $CLOUD_STATE/lane, the key from
tools/cloud.env), keeps tools/clouddash/sampler.py running there, and pulls the sampler's new lines
into design/out/cloud/usage/<instance>.jsonl (the history the page shows, across box stop/start).
A sample's jobs are cloud-run checkouts (~/jobs/<ref7>-<pid>, or work-<hash>-<pid> for test:changed
and @work runs); labels() names each by its session: the owner column of the batch queues
(design/out/cloud-queue*.journal, or the old .tsv, here and in .claude/worktrees/*), whose ref starts with that ref7.
/api/kpi serves the batch KPI lines (design/out/cloud/kpi.jsonl, tools/cloud_kpi.py) for the trend card.
The server only answers GET; nothing on the page acts on the box.
"""
import glob
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))


def main_checkout():
    """The batch queues, statuses and the usage cache live in the main checkout, also when run from a worktree."""
    r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=HERE,
                       capture_output=True, text=True)
    return os.path.dirname(r.stdout.strip()) if r.returncode == 0 else os.path.dirname(os.path.dirname(HERE))


ROOT = main_checkout()
STATE = os.environ.get("SP2_CLOUD_STATE", os.path.expanduser("~/.cache/sp2-cloud"))
KEY = os.path.expanduser("~/.secrets/sp2-cloud.pem")
CACHE = os.path.join(ROOT, "design", "out", "cloud", "usage")
POLL = 5.0
KEEP_S = 3 * 86400


def labels(names, root=ROOT):
    """job dir name -> session label, from the batch queues' (owner, ref) rows: the journal's add events, the old tsv rows."""
    owners = {}
    files = []
    for ext in ("journal", "tsv"):
        files += glob.glob(os.path.join(root, f"design/out/cloud-queue*.{ext}"))
        files += glob.glob(os.path.join(root, f".claude/worktrees/*/design/out/cloud-queue*.{ext}"))
    for path in files:
        try:
            with open(path) as f:
                for line in f:
                    c = line.rstrip("\n").split("\t")
                    if path.endswith(".journal"):  # <ts> add <id> <owner> <sha> …
                        if len(c) > 4 and c[1] == "add":
                            owners.setdefault(c[4][:7], set()).add(c[3])
                    elif len(c) > 2 and not line.startswith("#"):
                        owners.setdefault(c[2][:7], set()).add(c[1])
        except OSError:
            continue
    out = {}
    for n in names:
        head = n.split("-", 1)[0]
        if head == "work":
            out[n] = "gate / ad-hoc"
        else:
            out[n] = "+".join(sorted(owners.get(head, ()))) or f"ref {head}"
    return out


def kpis(root=ROOT, last=60):
    """The last batch KPI lines (a torn or foreign line is skipped)."""
    rows = []
    try:
        with open(os.path.join(root, "design", "out", "cloud", "kpi.jsonl")) as f:
            for line in f.readlines()[-last:]:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


class Box:
    """The poller's state: rows of the current instance, box reachability, batch and spend."""

    def __init__(self):
        self.lock = threading.Lock()
        self.rows, self.iid, self.ip = [], None, None
        self.status, self.err, self.seen = "starting", "", 0.0
        self.batch, self.spent, self.started = {}, "", set()

    def lane(self):
        try:
            with open(os.path.join(STATE, "lane")) as f:
                iid, ip = f.read().split()[:2]
            return iid, ip
        except (OSError, ValueError):
            return None, None

    def ssh(self, ip, cmd, stdin=None, timeout=20):
        return subprocess.run(
            ["ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "StrictHostKeyChecking=no",
             "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ControlMaster=auto",
             "-o", f"ControlPath={STATE}/dash-%C", "-o", "ControlPersist=60", f"ubuntu@{ip}", cmd],
            input=stdin, capture_output=True, text=True, timeout=timeout)

    def load(self, iid):
        rows, cut = [], time.time() - KEEP_S
        try:
            with open(os.path.join(CACHE, f"{iid}.jsonl")) as f:
                rows = [r for r in map(json.loads, f) if r["t"] >= cut]
        except (OSError, ValueError):
            pass
        return rows

    def ensure(self, ip):
        """Copy the sampler if it changed and run it as the sp2-sampler systemd unit (once per box address).

        A unit, because a process backgrounded from an ssh session is killed when the session ends. Its
        name and its cwd (/) are outside what tools/cloud-idle.sh counts as a job (sp2-job-* units,
        processes under ~/jobs), so the sampler never keeps an idle box up.
        """
        with open(os.path.join(HERE, "sampler.py")) as f:
            src = f.read()
        r = self.ssh(ip, "cat > ~/sp2-sampler.py.new; if ! cmp -s ~/sp2-sampler.py.new ~/sp2-sampler.py; then "
                     "mv ~/sp2-sampler.py.new ~/sp2-sampler.py; sudo systemctl stop sp2-sampler 2>/dev/null; fi; "
                     "rm -f ~/sp2-sampler.py.new; systemctl is-active -q sp2-sampler || { "
                     "sudo systemctl reset-failed sp2-sampler 2>/dev/null; sudo systemd-run -q --unit=sp2-sampler "
                     "--uid=ubuntu -p Restart=always -p Environment=HOME=/home/ubuntu /usr/bin/python3 "
                     "/home/ubuntu/sp2-sampler.py; }", stdin=src)
        if r.returncode != 0:
            raise OSError(r.stderr.strip() or f"ssh exit {r.returncode}")
        self.started.add(ip)

    def poll(self):
        iid, ip = self.lane()
        if iid != self.iid:
            rows = self.load(iid) if iid else []
            with self.lock:
                self.iid, self.ip, self.rows = iid, ip, rows
        self.ip = ip
        if not ip:
            self.status, self.err = "no box", "no lane in " + STATE
            return
        try:
            if ip not in self.started:
                self.ensure(ip)
            last = self.rows[-1]["t"] if self.rows else 0
            r = self.ssh(ip, f"awk -F'[:,]' '$2+0 > {last}' ~/sp2-usage.jsonl 2>/dev/null; true")
            if r.returncode != 0:
                raise OSError(r.stderr.strip() or f"ssh exit {r.returncode}")
            new = [json.loads(ln) for ln in r.stdout.splitlines() if ln.startswith("{")]
            if new:
                os.makedirs(CACHE, exist_ok=True)
                with open(os.path.join(CACHE, f"{iid}.jsonl"), "a") as f:
                    f.writelines(json.dumps(x) + "\n" for x in new)
                cut = time.time() - KEEP_S
                with self.lock:
                    self.rows = [x for x in self.rows if x["t"] >= cut] + new
            self.status, self.err, self.seen = "up", "", time.time()
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            self.started.discard(ip)
            self.status, self.err = "unreachable", str(e)[:200]

    def extras(self):
        """The newest batch's status file and the total spend against the cap (tools/cloud-bill.sh cloud_spent)."""
        dirs = sorted(glob.glob(os.path.join(ROOT, "design/out/cloud/batch-*/status")))
        batch = {}
        if dirs:
            try:
                with open(dirs[-1]) as f:
                    batch = dict(kv.split("=", 1) for kv in f.read().split() if "=" in kv)
                batch["name"] = os.path.basename(os.path.dirname(dirs[-1]))
            except OSError:
                pass
        r = subprocess.run(["bash", "-c", ". tools/cloud-state.sh && echo \"$(cloud_spent) $CLOUD_CAP\""],
                           cwd=ROOT, capture_output=True, text=True)
        self.batch, self.spent = batch, r.stdout.strip()

    def run(self):
        n = 0
        while True:
            self.poll()
            if n % 6 == 0:
                self.extras()
            n += 1
            time.sleep(POLL)

    def view(self, since):
        with self.lock:
            rows = [r for r in self.rows if r["t"] > since]
        names = sorted({n for r in rows for n in r["jobs"]})
        return {"iid": self.iid, "ip": self.ip, "status": self.status, "err": self.err, "seen": self.seen,
                "rows": rows, "labels": labels(names), "batch": self.batch, "spent": self.spent}


BOX = Box()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                self.send(200, "text/html; charset=utf-8", f.read())
        elif u.path == "/api/usage":
            since = float(parse_qs(u.query).get("since", ["0"])[0] or 0)
            self.send(200, "application/json", json.dumps(BOX.view(since)).encode())
        elif u.path == "/api/kpi":
            self.send(200, "application/json", json.dumps(kpis()).encode())
        else:
            self.send(404, "text/plain", b"not found")

    def send(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", 8720))
    threading.Thread(target=BOX.run, daemon=True).start()
    print(f"clouddash: http://127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
