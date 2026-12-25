"""One Move, the hub killed (SIGKILL) at a named point of it, the hub started again: what the CLI and the page's own socket say about that
Move, and how many moves the board was told to make (board.py's log, never the host's bookkeeping). One JSON document per case.

  cd <checkout> && PYTHONPATH=$PWD uv run --frozen python …/restart_recovery/moves.py POINT N OUTDIR

POINT: hub.py's asked, intent, sent, sent1, end, end1; `midway` (the harness kills the hub's process once a frame shows the Move at 0.3);
`none` (nothing is killed until the Move has ended and been saved: then the same kill), `twice` (as none, and the Move is given a second time
by another client: the board's count must say 2), `resend` and `pagelies` (hub.py RR_BREAK, on a midway kill). The last three must FAIL `judge`."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
HERE = Path(__file__).resolve().parent

from host.client.api import Client  # noqa: E402
from host.session import holding  # noqa: E402
from tests.deploy_harness import MODES_HOLD  # noqa: E402
from tests.jobhub import Hub, free_port, record, records, same  # noqa: E402
from tests.realws import loaded  # noqa: E402

GAP = 0.5  # plant s without a new target that ends an episode
FEW = 10  # new targets: a Move is a run of hundreds, a hold taken at another pose (an Enable after a stop) is one step
SPEED = "0.04"  # (3 to 4 s for the 10 mm above home from the cold pose)
BREAK = {"resend": "resend", "pagelies": "pagelies"}


class Page(Client):
    """The operator page's own socket (web/control/link.js: /ws?progress=1&role=gui) with the browser's messages, no lease. The hub takes a
    connection for a page only with its own Origin on it, as a browser sends it (host/session/leasing.py on_page)."""

    def __init__(self, url: str) -> None:
        agent, holding.ws_url = holding.ws_url, lambda b: b.rstrip("/") + "/ws?progress=1&role=gui"
        try:
            super().__init__(url, loaded(240))
        finally:
            holding.ws_url = agent

    async def _connect(self, url: str) -> None:
        u = urlsplit(url)
        self._session = aiohttp.ClientSession(headers={"Origin": f"http://{u.netloc}"})
        self._ws = await self._session.ws_connect(url, max_msg_size=0)
        self._reader = asyncio.ensure_future(self._read())
        self._keeper = asyncio.ensure_future(self._keep())


class Bench(Hub):
    """tests/jobhub.py's hub with the board that outlives it and no tap (the daemon is the hub's own child, as deployed)."""

    def __init__(self, root: Path, point: str) -> None:
        super().__init__(root)
        self.point, self.log = point, root / "board.jsonl"
        self.sock = f"/tmp/rr-{os.getpid()}-{root.name}.sock"[:100]

    def env(self) -> dict:
        e = super().env()
        e.pop("SP2_ACC_TAP"), e.pop("SP2_ACC_DAEMON")
        kill = "" if self.point in ("none", "twice", "midway", *BREAK) else self.point
        return {
            **e, "SP2_DAEMON_BIN": str(self.daemon), "RR_SOCK": self.sock, "RR_LOG": str(self.log), "RR_POINT": kill,
            "RR_ARM": str(self.root / "arm"), "RR_MARK": str(self.root / "mark.json"),
            "RR_BREAK": BREAK.get(self.point, "") if self.lives > 1 else "",
        }  # fmt: skip

    def start(self) -> None:
        self.port, self.lives = free_port(), self.lives + 1
        argv = [sys.executable, str(HERE / "hub.py"), str(self.port), "--machine", "emu", "--powered", "--log", str(self.state / "link.jsonl")]
        with (self.root / f"hub-{self.lives}.err").open("w") as err:
            self.proc = subprocess.Popen(
                [*MODES_HOLD, *argv], cwd=ROOT, env=self.env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                start_new_session=True,
            )  # fmt: skip
        self.observer = self.page()
        self.observer.frame(timeout=loaded(120))

    def children(self) -> list[int]:
        out = subprocess.run(["pgrep", "-g", str(self.proc.pid)], capture_output=True, text=True).stdout
        return [int(p) for p in out.split() if int(p) != self.proc.pid]

    def died(self) -> dict:
        """After the hub's process is gone: how long its daemon lived on, then the group cleared for the next life."""
        t0, left = time.time(), []
        while time.time() - t0 < 10 and (left := self.children()):
            time.sleep(0.05)
        said = {"children_gone_after_s": round(time.time() - t0, 2), "children_left": len(left)}
        self._drop_observer()
        self._reap()
        return said

    def rows(self) -> list[dict]:
        try:
            return [json.loads(x) for x in self.log.read_text().splitlines() if x.endswith("}")]
        except FileNotFoundError:
            return []

    def end_board(self) -> None:
        subprocess.run(["pkill", "-f", self.sock])


def episodes(rows: list[dict]) -> list[dict]:
    """The stretches in which the targets the board received kept changing: [{w0, w1, s, turn (rad, the largest net), q1}]."""
    out, run = [], []

    def close() -> None:
        if len(run) > 1:
            turn = max(abs(b - a) for a, b in zip(run[0]["q"], run[-1]["q"]))
            out.append({"w0": run[0]["w"], "w1": run[-1]["w"], "s": round(run[-1]["t"] - run[0]["t"], 2), "turn": round(turn, 4), "n": len(run), "q1": [round(x, 4) for x in run[-1]["q"]]})

    prev = None
    for r in (r for r in rows if r["k"] == "target"):
        if prev is not None and r["t"] - prev["t"] > GAP:
            close()
            run = [prev]  # (a Move's first change starts from the level the board stood at)
        run.append(r)
        prev = r
    close()
    return out


def moves(b: Bench) -> list[dict]:
    return [e for e in episodes(b.rows()) if e["n"] >= FEW]


def turned(b: Bench, since: float) -> float:
    """The most any crank of the plant itself turned (rad) between two of the board's ten-a-second notes since wall time `since`."""
    at = [r["q"] for r in b.rows() if r["k"] == "at" and r["w"] >= since]
    return round(max((max(q[i] for q in at) - min(q[i] for q in at) for i in range(6)), default=0.0), 4) if at else -1.0


def find(b: Bench, job: str | None, target: list[float], page: Page) -> dict:
    """What the CLI and the page's socket say about the Move now: by its id when any client was told one, and in the newest ten."""
    cli_list, page_list = b.cli("job", "--list", "10"), page.ask({"type": "job", "list": 10})
    mine = lambda rs: [r for r in rs if same(r.get("target"), target, 1e-3)]  # noqa: E731
    cl, pl = mine(records(cli_list)), mine(page_list["jobs"])
    job = job or (cl[0]["job"] if cl else None)
    out = {"id": job, "cli_list": cl, "page_list": pl, "cli": None, "page": None}
    if job is not None:
        doc = b.cli("job", job)
        out["cli"] = record(doc) if doc["ok"] else {"refused": doc["error"]}
        try:
            out["page"] = page.ask({"type": "job", "job": job})
        except Exception as e:  # noqa: BLE001 a refusal is an answer: written down
            out["page"] = {"refused": str(e)}
    f = page.frame(fresh=True)["host"]
    out["page_frame"] = {"move": f.get("move"), "moved": f.get("moved")}
    return out


def brief(r) -> str:
    if r is None:
        return "none"
    if isinstance(r, list):
        return ",".join(map(brief, r)) or "not listed"
    return "refused" if "refused" in r else r["status"] + (f"/{r['outcome']}" if r.get("outcome") else "")


def wait(what, s: float):
    end = time.monotonic() + loaded(s)
    while time.monotonic() < end:
        if (got := what()) is not None:
            return got
        time.sleep(0.05)
    return None


def case(point: str, root: Path) -> dict:
    root.mkdir(parents=True)
    b = Bench(root, point)
    out: dict = {"point": point, "root": root.name}
    try:
        b.start()
        b.bring_on()
        a, home = b.above_home(10.0), b.home()
        page = Page(b.url)
        time.sleep(1.0)
        out["before"] = len(moves(b))
        (root / "arm").write_text("")
        box: dict = {}

        def give() -> None:
            try:
                box["doc"] = b.cli("move", "--target=" + ",".join(f"{x:.4f}" for x in a), "--speed", SPEED, who="mover")
            except Exception as e:  # noqa: BLE001
                box["doc"] = {"exception": repr(e)}

        hand = threading.Thread(target=give)
        hand.start()
        if point in ("midway", *BREAK):
            page.wait_for(lambda f: (f["host"]["move"] or {}).get("progress", 0) >= 0.3, loaded(60))
        elif point in ("none", "twice"):
            hand.join(loaded(120))
            time.sleep(1.0)
            if point == "twice":
                b.cli("move", "--target=" + ",".join(f"{x:.4f}" for x in home), "--speed", SPEED, who="again")
                time.sleep(1.0)
        if point in ("none", "twice", "midway", *BREAK):
            os.kill(b.proc.pid, signal.SIGKILL)
        out["killed"] = wait(b.proc.poll, 90)
        out["kill_wall"] = time.time()
        try:
            out["mark"] = json.loads((root / "mark.json").read_text())
        except FileNotFoundError:
            out["mark"] = None
        last = page._frame
        out["page_saw"] = {"move": last["host"].get("move"), "moved": last["host"].get("moved")}
        out["planned_told"] = page.planned
        page.close()
        out["after_kill"] = b.died()
        hand.join(loaded(120))
        out["cli_said"] = box.get("doc")
        (root / "arm").unlink()
        out["journal_after_kill"] = [{k: r.get(k) for k in ("job", "event", "outcome", "target")} for r in b.journal()]
        doc = out["cli_said"] or {}
        job = next((x for x in (doc.get("job"), (doc.get("result") or {}).get("job") if isinstance(doc.get("result"), dict) else None, (doc.get("error") or {}).get("job") if isinstance(doc.get("error"), dict) else None) if x), None)
        out["id_client_was_told"] = job
        time.sleep(1.0)
        out["moves_until_restart"] = moves(b)[out["before"] :]
        still = time.time()

        b.start()
        page = Page(b.url)
        first = page.frame()
        out["back"] = {"power": first["host"]["power"], "moved": first["host"].get("moved"), "move": first["host"].get("move")}
        out["found"] = find(b, job, a, page)
        time.sleep(3.0)
        out["moves_after_restart"] = len(moves(b)) - out["before"]
        b.bring_on()
        time.sleep(1.0)
        out["found_on"] = find(b, job, a, page)
        time.sleep(4.0)
        now = moves(b)[out["before"] :]
        out["moves_after_enable"] = len(now)
        out["plant_turned_after_restart"] = turned(b, still)
        there = [home[0], home[1], home[2] + 4.0, *home[3:]]
        doc = b.cli("move", "--target=" + ",".join(f"{x:.4f}" for x in there), "--speed", SPEED, who="next")
        time.sleep(1.0)
        out["next_move"] = {"ok": doc["ok"], "error": doc.get("error"), "result": (doc.get("result") or {}).get("job")}
        out["found_end"] = find(b, job, a, page)
        out["episodes"] = moves(b)[out["before"] :]
        out["moves_after_next"] = len(out["episodes"])
        out["new_holds"] = [{"n": e["n"], "turn": e["turn"], "w": e["w1"]} for e in episodes(b.rows()) if e["n"] < FEW]
        out["power_rows"] = [r["what"] for r in b.rows() if r["k"] == "PowerCmd"]
        page.close()
        b.stop()
    except BaseException as e:  # noqa: BLE001 a case that broke is a result, written down
        out["harness_error"] = f"{type(e).__name__}: {e}"
        out["hub_said"] = b.why()
    finally:
        b.close()
        b.end_board()
    out["judge"] = judge(out)
    return out


def judge(o: dict) -> dict:
    """The bar: no extra dispatch, one answer from both. `extra`: moves at the board that no client gave; `same`: the CLI's record and the
    page's are equal, whole, each time they were asked."""
    if "harness_error" in o:
        return {"ok": False, "why": ["harness: " + o["harness_error"]]}
    why, first = [], o["moves_until_restart"]
    most = 0 if o["point"] in ("asked", "intent") else 1
    if len(first) > most:
        why.append(f"the board got {len(first)} moves before the restart, at most {most} was given")
    if o["moves_after_restart"] != len(first):
        why.append("a move after the restart that nobody gave")
    if o["moves_after_enable"] != len(first):
        why.append("a move after Enable that nobody gave")
    if o["plant_turned_after_restart"] > 0.02:
        why.append(f"the cranks turned {o['plant_turned_after_restart']} rad after the restart with no Move given")
    if o["moves_after_next"] != o["moves_after_enable"] + 1:
        why.append(f"the next Move counted {o['moves_after_next'] - o['moves_after_enable']} at the board, not 1")
    for at in ("found", "found_on", "found_end"):
        f = o[at]
        if f["cli"] != f["page"] and not ("refused" in (f["cli"] or {}) and "refused" in (f["page"] or {})):
            why.append(f"{at}: the CLI and the page's socket differ: {brief(f['cli'])} / {brief(f['page'])}")
        if f["cli_list"] != f["page_list"]:
            why.append(f"{at}: their lists differ")
    if len({brief(o[at]["cli"]) for at in ("found", "found_on", "found_end")}) > 1:
        why.append("the answer changed later")
    return {"ok": not why, "why": why}


def line(o: dict) -> str:
    if "harness_error" in o:
        return f"{o['point']:9} HARNESS {o['harness_error'][:300]} | {o['hub_said'][:300]}"
    f = o["found_end"]
    turned = [e["turn"] for e in o["moves_until_restart"]]
    return (
        f"{o['point']:9} {'ok  ' if o['judge']['ok'] else 'FAIL'} board {len(turned)} {turned} +restart {o['moves_after_restart'] - len(turned)}"
        f" +enable {o['moves_after_enable'] - o['moves_after_restart']} +next {o['moves_after_next'] - o['moves_after_enable']}"
        f" (cranks {o['plant_turned_after_restart']} rad) | cli {brief(f['cli'])} list {brief(f['cli_list'])} | page {brief(f['page'])} list {brief(f['page_list'])}"
        f" | client had been told: id {bool(o['id_client_was_told'])}, moved {o['page_saw']['moved']} | {o['judge']['why']}"
    )


if __name__ == "__main__":
    point, n, folder = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    root = Path(os.environ.get("RR_TMP", "/tmp")) / f"rr-{os.getpid()}" / f"{point}-{n}"
    t0 = time.time()
    o = case(point, root)
    o["took_s"] = round(time.time() - t0, 1)
    o["sha"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    (folder / f"{point}-{n}.json").write_text(json.dumps(o, indent=1))
    print(line(o), f"| {o['took_s']} s", flush=True)
    sys.exit(0 if o["judge"]["ok"] else 1)
