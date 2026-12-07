"""The text of LOG! (firmware/g474/core/fw_diag.c, the same on the board and on the emulator): parsed into what it says.

    text = N <boot note>|reset=<code>      this boot's reason (the note: the crash's place, else the reset cause)
           M <boot note 2>
           P tick n= avg= max= rx n= avg= max= usb n= max= (cycles) cpu: a of b ON samples …, main loop starved …: n times, longest m ms, iwdg pr= rlr=
           L <leg> skips= slips= … (one per leg, six)
           <the console's last lines, as the core said them>
           LOG end

`parse_log(text)` -> {"reset", "boot", "boot2", "tick", "rx", "usb", "cpu", "starve", "iwdg", "legs", "history"}. The numbers are ints (the
C's %lu/%ld), the per-leg fields are the raw text of each `key=value` (their lists stay strings). Fields the emulator does not model read 0.
Pinned by the format strings in fw_diag.c: a change there is a change here."""

from __future__ import annotations

import re

_P = re.compile(
    r"^P tick n=(\d+) avg=(\d+) max=(\d+) rx n=(\d+) avg=(\d+) max=(\d+) usb n=(\d+) max=(\d+) \(cycles; 170 MHz\) "
    r"cpu: (\d+) of (\d+) ON samples \(1 kHz\) in an interrupt handler, main loop starved 30 ms or more: (\d+) times, "
    r"longest (\d+) ms, iwdg pr=(\d+) rlr=(\d+)$"
)
_L = re.compile(r"^L (\d+) (.*)$")


def parse_log(text: str) -> dict:
    """LOG!'s text -> its fields (see the module doc); `complete`: the terminator "LOG end" is there (a read that got it all).
    ValueError when the N or P line is not there (not a LOG! answer)."""
    lines = text.split("\n")
    out: dict = {"legs": [], "history": ""}
    n_line = next((ln for ln in lines if ln.startswith("N ")), None)
    if n_line is None or "|reset=" not in n_line:
        raise ValueError("not LOG!: no N line")
    boot, _, reset = n_line[2:].rpartition("|reset=")
    out["boot"], out["reset"] = boot, int(reset)
    m_line = next((ln for ln in lines if ln.startswith("M ")), None)
    out["boot2"] = "" if m_line is None else m_line[2:]
    p = next((ln for ln in lines if ln.startswith("P tick ")), None)
    if p is None:
        raise ValueError("not LOG!: no P line")
    g = _P.match(p)
    if g is None:
        raise ValueError(f"P line not in the format fw_diag.c writes: {p!r}")
    v = [int(x) for x in g.groups()]
    out["tick"] = {"n": v[0], "avg": v[1], "max": v[2]}
    out["rx"] = {"n": v[3], "avg": v[4], "max": v[5]}
    out["usb"] = {"n": v[6], "max": v[7]}
    out["cpu"] = {"on_irq": v[8], "on": v[9]}
    out["starve"] = {"n": v[10], "longest_ms": v[11]}
    out["iwdg"] = {"pr": v[12], "rlr": v[13]}
    idx = lines.index(p)
    rest = lines[idx + 1 :]
    body = []
    for k, ln in enumerate(rest):
        lg = _L.match(ln)
        if lg is None:
            body = rest[k:]
            break
        fields = dict(tok.split("=", 1) for tok in lg.group(2).split() if "=" in tok)
        out["legs"].append({"leg": int(lg.group(1)), **fields})
    hist = "\n".join(body)
    out["complete"] = hist.endswith("LOG end\n") or hist == "LOG end"  # the terminator fw_diag.c writes last
    if out["complete"]:
        hist = hist[: len(hist) - len("LOG end") - (1 if hist.endswith("\n") else 0)]
    out["history"] = hist
    return out
