"""The same changes on a served hub of the emulated machine, by the real CLI: `python …/stale_served.py OUTDIR`.

A leg's drive goes silent, answers again and goes silent again while the hub runs, its own recovery on. Every `next` the CLI's status gives is
kept with its time; `power reboot LEG`, taken from it, is sent again after each change. The board's log says which commands it got and how it
answered (board.py). The last lines count the reboots the board took and who asked for them."""

import json
import os
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from moves import Bench, wait  # noqa: E402

LEG = 2


def hand(b, line: str) -> None:
    """One line for the board (host/emu/emulator.py `fault <leg> <kind> [off]`), beside its hub."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
        c.connect(b.sock)
        c.sendall((line + "\n").encode())
        time.sleep(0.2)


def main(folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    root = Path(os.environ.get("RR_TMP", "/tmp")) / f"rr-{os.getpid()}" / "served"
    root.mkdir(parents=True)
    b, rows, t0 = Bench(root, "none"), [], time.time()
    step = f"power reboot {LEG}"

    def look(what: str) -> dict:
        d = b.digest(b.frame())
        r = {"at": round(time.time() - t0, 2), "what": what, **{k: d.get(k) for k in ("power", "fault", "next", "waiting", "lost", "held", "drives")}}
        rows.append(r)
        print(json.dumps(r), flush=True)
        return d

    def send(what: str) -> dict:
        n = len(b.rows())
        doc = b.cli(*step.split())
        time.sleep(0.5)
        got = [f"{r['what']}" if r["k"] == "PowerCmd" else f"reply ok={r['ok']} {r['text']}" for r in b.rows()[n:] if r["k"] in ("PowerCmd", "Reply")]
        r = {"at": round(time.time() - t0, 2), "sent": step, "when": what, "ok": doc["ok"], "error": doc.get("error"), "board": got}
        rows.append(r)
        print(json.dumps(r), flush=True)
        return r

    def follow(what: str, s: float, until=lambda d: False) -> dict:
        """The digests for `s` wall s or until `until`: a line for each change of `next`, power or waiting."""
        end, last, d = time.monotonic() + s, None, None
        while time.monotonic() < end:
            d = b.digest(b.frame())
            key = (d.get("power"), str(d.get("next")), bool(d.get("waiting")), str(d.get("fault")))
            if key != last:
                last = key
                look(what)
            if until(d):
                break
        return d

    try:
        b.start()
        b.bring_on()
        look("on")
        send("the machine on, every leg reading")
        hand(b, f"fault {LEG} mute")
        follow("the drive went silent", 6.0)
        send("the drive silent")
        follow("still silent", 3.0)
        hand(b, f"fault {LEG} mute off")
        named = follow("the drive answers again", 8.0, lambda d: step in (d.get("next") or []))
        if step in (named.get("next") or []):
            send("named by `next`, nothing changed")
        follow("after it", 8.0, lambda d: d.get("power") in ("off", "stopped", "on") and not d.get("waiting") and not d.get("fault"))
        send("every leg reads again")
        b.bring_on()
        look("on again")
        send("on again")
        b.cli("power", "stop")
        b.cli("power", "release")
        wait(lambda: True if b.digest(b.frame())["power"] == "off" else None, 20)
        send("off, every leg reading")
        hand(b, f"fault {LEG} mute")
        follow("silent while off", 4.0)
        hand(b, f"fault {LEG} mute off")
        follow("answers while off", 1.0, lambda d: step in (d.get("next") or []))
        hand(b, f"fault {LEG} mute")
        time.sleep(1.0)
        send("silent again, 1 s after")
        hand(b, f"fault {LEG} mute off")
        follow("answers at last", 10.0, lambda d: d.get("power") in ("off", "stopped") and not d.get("waiting") and not d.get("fault"))
        b.bring_on()
        look("on at the end")
        b.stop()
    finally:
        b.close()
        b.end_board()
        (folder / "served.json").write_text(json.dumps({"rows": rows, "board": [r for r in b.rows() if r["k"] != "target"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]).resolve()))
