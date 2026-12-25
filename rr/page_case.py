"""The real page across a restart: `python …/page_case.py POINT OUTDIR` (POINT: midway, sent1, end, end1, none as in moves.py). The page (page.mjs, a real
browser) gives the Move, its hub is killed there and started again on the same port; then the CLI is asked for the same Move, and what the page says beside it."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import moves as M  # noqa: E402
from tests.realws import loaded  # noqa: E402


def main(point: str, folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    root = Path(os.environ.get("RR_TMP", "/tmp")) / f"rr-{os.getpid()}" / f"page-{point}"
    root.mkdir(parents=True)
    port = M.free_port()
    M.free_port = lambda: port  # (the page dials the port it was served from)
    b, out = M.Bench(root, point), {"point": point}
    node = None
    try:
        b.start()
        b.bring_on()
        b.cli("move", "--target=" + ",".join(f"{x:.4f}" for x in b.home()), "--speed", "0.5")
        time.sleep(1)
        out["before"] = len(M.moves(b))
        node = subprocess.Popen(["node", str(M.HERE / "page.mjs"), b.url, str(folder)], cwd=M.ROOT)
        if point not in ("midway", "none"):
            (root / "arm").write_text("")
        if point in ("midway", "none"):
            assert M.wait(lambda: True if (folder / "going").exists() or node.poll() is not None else None, 200)
            if point == "midway":
                b.observer.wait_for(lambda f: (f["host"]["move"] or {}).get("progress", 0) >= 0.3, loaded(60))
            else:
                b.observer.wait_for(lambda f: f["host"]["move"] is None and f["host"].get("moved"), loaded(90))
                time.sleep(2)
            os.kill(b.proc.pid, signal.SIGKILL)
        out["killed"], out["kill_wall"] = M.wait(b.proc.poll, 200), time.time()
        out["after_kill"] = b.died()
        (root / "arm").unlink(missing_ok=True)
        time.sleep(3)
        b.start()
        time.sleep(4)
        b.bring_on()
        time.sleep(3)
        listed = M.records(b.cli("job", "--list", "3"))
        out["cli_newest"] = [{k: r.get(k) for k in ("job", "status", "outcome", "target", "by")} for r in listed]
        (folder / "shot").write_text("")
        time.sleep(3)
        out["moves_at_board"] = len(M.moves(b)) - out["before"]
        (folder / "stop").write_text("")
        node.wait(60)
        b.stop()
    except BaseException as e:  # noqa: BLE001 a case that broke is a result, written down
        out["harness_error"] = f"{type(e).__name__}: {e} | {b.why()}"
    finally:
        if node is not None and node.poll() is None:
            node.kill()
        b.close()
        b.end_board()
    try:
        page = json.loads((folder / "page.json").read_text())
    except (OSError, ValueError) as e:
        page = {"failed": repr(e)}
    (folder / "case.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out))
    for r in page.get("shown", []):
        print("  shown", round(r["at"], 1), {k: v for k, v in r.items() if k != "at"})
    print("  sent", [(round(r["at"], 1), r.get("open") or r["type"], r.get("action")) for r in page.get("sent", [])])
    print("  got", page.get("got"), "| failed", page.get("failed"), "| page errors", page.get("errors"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], Path(sys.argv[2]).resolve()))
