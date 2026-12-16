"""What each interrupt costs: one command reads the G474's LOG! (`fw log`), parses it with host/link/fwdiag.py (the one parser) and says each source's
share of the interrupt time; `--diff` says it for the time between two readings (before and after an experiment).

    uv run python -m host.client.fwirq [--hub real] [--wait S] [--save FILE]     read now (drives off: `fw log`'s own rule); --save keeps the reading
    uv run python -m host.client.fwirq --text FILE                               the same from a LOG! text (`-`: stdin), no hub
    uv run python -m host.client.fwirq --diff BEFORE AFTER                       two saved readings (or two LOG! texts): the time between them

Output: the one JSON document of host/client/envelope.py (`result.share`, `result.line`), and `line` alone on stderr. `of_interrupt_time_pct` is each
source over the four's summed handler cycles (tick event = TIM2, can1/can2 = FDCAN1/2, usb = OTG), `vs_tick_pct` each of the three over the tick event,
`sampled_irq_pct` the 1 kHz sampler's own count of ON samples taken inside a handler (a second, independent figure for the total).

An experiment, and what each step needs (software = this host does it; a person = hands at the bench):
  1. software: `fw irq --hub real --save before.json`     (the drives off; a reading with them on is refused, not wrong)
  2. the change under test:
       software: `host.client --hub real power motor off|on`  (the G474's 24 V motor-supply MOSFET, PE4: this is "cut only the 24 V" in software)
       software: a flash (OTA / the flash tools: the one who owns the board)
       a PERSON: pulling the 24 V mains plug (the supply itself), unplugging or replugging the USB cable (the link goes: no reading while it is out,
                 and a read after it is a new connection), anything at the board's connectors
  3. software: `fw irq --hub real --save after.json`, then `fw irq --diff before.json after.json`
A reboot between the readings (a USB unplug that resets the board, a power cut that does) is flagged `restarted`: the second reading then stands
alone and is not a difference."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from host.link import fwdiag

from . import envelope
from .api import Client
from .cli import failure_doc, hub_url

VERB = "fw irq"


def read_text(url: str, wait: float, timeout: float) -> str:
    """The LOG! text of the board behind `url` (`fw log`: refused while a drive is on or the link is streaming; the refusal says which)."""
    with Client(url, timeout) as c:
        got = c.ask({"type": "fw", "action": "log", "wait": wait}, timeout=timeout)
    if not isinstance(got, dict) or not got.get("text"):
        raise RuntimeError(f"fw log answered no text: {got!r}")
    return str(got["text"])


def reading(text: str, at: float) -> dict:
    """A LOG! text -> the reading (what --save keeps): the counts, when it was read, and whether the text was whole."""
    parsed = fwdiag.parse_log(text)
    return {"at": round(at, 3), "complete": parsed["complete"], "counts": fwdiag.irq_counts(parsed)}


def load(path: str) -> dict:
    """A saved reading, or a LOG! text, from a file (`-`: stdin) -> the reading."""
    raw = sys.stdin.read() if path == "-" else Path(path).read_text()
    if raw.lstrip().startswith("{"):
        doc = json.loads(raw)
        if "counts" not in doc:
            raise ValueError(f"{path}: JSON, but not a reading of this command (no `counts`)")
        return doc
    return reading(raw, Path(path).stat().st_mtime if path != "-" else time.time())


def result_of(counts: dict, **extra: object) -> dict:
    share = fwdiag.irq_share(counts)
    return {"share": share, "line": fwdiag.irq_line(share), **extra}


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="host.client.fwirq", description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--hub", default="real", help="dev | sim | real (default) | emu:<port> | URL")
    ap.add_argument("--wait", type=float, default=1.0, help="s the board is given to say its LOG! (fw log --wait)")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--save", metavar="FILE", help="keep this reading (for --diff)")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--text", metavar="FILE", help="a LOG! text (- = stdin) instead of a hub")
    what.add_argument(
        "--diff", nargs=2, metavar=("BEFORE", "AFTER"), help="the time between two readings (saved, or LOG! texts)"
    )
    return ap


def run(ns: argparse.Namespace) -> dict:
    if ns.diff:
        a, b = (load(p) for p in ns.diff)
        d = fwdiag.irq_diff(a["counts"], b["counts"])
        note = fwdiag.SINCE_BOOT if d["restarted"] else None
        return result_of(
            d, restarted=d["restarted"], seconds=round(b["at"] - a["at"], 1), **({"note": note} if note else {})
        )
    if ns.text:
        rd = load(ns.text)
    else:
        rd = reading(read_text(hub_url(ns.hub), ns.wait, ns.timeout), time.time())
    if ns.save:
        Path(ns.save).write_text(json.dumps(rd) + "\n")
    return result_of(rd["counts"], at=rd["at"], complete=rd["complete"], **({"saved": ns.save} if ns.save else {}))


def main(argv: list[str] | None = None) -> None:
    envelope.begin()
    ns = parser().parse_args(argv)
    try:
        res = run(ns)
    except (
        ValueError
    ) as e:  # no I line, a malformed LOG!, a file that is not a reading, a bad --hub: said, not a traceback
        envelope.emit(envelope.failure(VERB, "refused", str(e), None))
        return
    except Exception as e:  # noqa: BLE001 a refusal of the hub, a timeout, no connection: the one document, as every command ends (cli.failure_doc)
        envelope.emit(failure_doc(VERB, e, None))
        return
    print(res["line"], file=sys.stderr)
    envelope.emit(envelope.success(VERB, res, None))


if __name__ == "__main__":
    main()
