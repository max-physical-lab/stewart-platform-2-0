"""A leg that goes silent, on a served hub of the emulated machine, by the real CLI: `python …/stale_served.py nowait|wait N OUTDIR`.

`nowait`: the machine off, no turn wait: the drive of LEG goes silent. 2.5 s later (its heartbeat 0.7 s old at most) `next` is read, the
reboot sent as `next` names it, and 3 s later the board is asked again. Then the drive answers and `next` is followed to `on`.
`wait`: the hub started over a drive already silent (its turn wait holds): the same reboot sent; then the drive answers and the wait ends by
itself: sent again, and once more when off; then the drive is silent again: sent 2.5 s later.
What the board got, how it answered and which drives it hears are the board's own log (board.py)."""

import json
import os
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from moves import Bench, wait  # noqa: E402

LEG = 2
STEP = f"power reboot {LEG}"


def hand(b, line: str) -> None:
    """One line for the board (host/emu/emulator.py `fault <leg> <kind> [off]`), beside its hub."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
        c.connect(b.sock)
        c.sendall((line + "\n").encode())
        time.sleep(0.05)


def look(b, what: str) -> dict:
    d, at = b.digest(b.frame()), [r for r in b.rows() if r["k"] == "at"][-1]
    r = {"what": what, "power": d.get("power"), "next": d.get("next"), "waiting": bool(d.get("waiting")), "fault": d.get("fault")}
    r["board"] = {"state": at["state"], "reads": bool(at["qok"] >> LEG & 1), "answers": LEG in (at["back"] or ())}
    print(json.dumps(r), flush=True)
    return r


def send(b, when: str) -> dict:
    n, before = len(b.rows()), look(b, "before: " + when)
    doc = b.cli(*STEP.split())
    time.sleep(0.5)
    got = [r["what"] if r["k"] == "PowerCmd" else f"reply ok={r['ok']} {r['text']}" for r in b.rows()[n:] if r["k"] in ("PowerCmd", "Reply") and ("reboot" in r.get("what", "reboot"))]
    r = {"sent": STEP, "when": when, "named": STEP in (before["next"] or []), "ok": doc["ok"], "error": doc.get("error"), "result": doc.get("result"), "board got": got, "before": before}
    print(json.dumps({k: v for k, v in r.items() if k != "before"}), flush=True)
    return r


def off(b) -> None:
    b.bring_on()
    b.cli("power", "stop")
    wait(lambda: True if b.digest(b.frame())["power"] == "stopped" else None, 20)
    b.cli("power", "release")
    assert wait(lambda: True if b.digest(b.frame())["power"] == "off" else None, 20)


def nowait(b, rows: list) -> None:
    off(b)
    hand(b, f"fault {LEG} mute")
    assert wait(lambda: True if b.digest(b.frame())["power"] == "fault" else None, 20)
    time.sleep(2.5)
    rows.append(send(b, "silent, no turn wait"))
    time.sleep(3.0)
    rows.append(look(b, "3 s after it"))
    hand(b, f"fault {LEG} mute off")
    time.sleep(1.5)
    rows.append(look(b, "the drive answers"))
    b.bring_on()
    rows.append(look(b, "on by `next`"))


def waits(b, rows: list) -> None:
    off(b)
    b.stop()
    hand(b, f"fault {LEG} mute")
    b.start()
    assert wait(lambda: True if b.digest(b.frame()).get("waiting") else None, 60)
    time.sleep(2.5)
    rows.append(send(b, "silent, the turn wait holds"))
    hand(b, f"fault {LEG} mute off")
    assert wait(lambda: True if not b.digest(b.frame()).get("waiting") else None, 60)
    rows.append(send(b, "the wait lifted by itself"))
    b.cli("power", "release")
    assert wait(lambda: True if b.digest(b.frame())["power"] == "off" else None, 20)
    rows.append(send(b, "the wait lifted, then off"))
    hand(b, f"fault {LEG} mute")
    assert wait(lambda: True if b.digest(b.frame())["power"] == "fault" else None, 20)
    time.sleep(2.5)
    rows.append(send(b, "the wait lifted, the leg silent again"))
    time.sleep(3.0)
    rows.append(look(b, "3 s after it"))
    hand(b, f"fault {LEG} mute off")
    time.sleep(1.5)


def main(case: str, n: int, folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    root = Path(os.environ.get("RR_TMP", "/tmp")) / f"rr-{os.getpid()}" / f"served-{case}"
    root.mkdir(parents=True)
    b, rows = Bench(root, "none"), []
    try:
        b.start()
        for k in range(n):
            print(f"== {case} {k}", flush=True)
            (nowait if case == "nowait" else waits)(b, rows)
            (folder / f"{case}.json").write_text(json.dumps(rows, indent=1))
        b.stop()
    except BaseException as e:  # noqa: BLE001 a case that broke is a result, written down
        print("HARNESS", type(e).__name__, e, b.why()[-600:], flush=True)
    finally:
        b.close()
        b.end_board()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]).resolve()))
