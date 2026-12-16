"""The text of LOG! (firmware/g474/core/fw_diag.c, the same on the board and on the emulator): parsed into what it says.

    text = N <boot note>|reset=<code>      this boot's reason (the note: the crash's place, else the reset cause)
           M <boot note 2>
           P tick n= avg= max= rx n= avg= max= usb n= max= (cycles) cpu: a of b ON samples …, main loop starved …: n times, longest m ms, iwdg pr= rlr=
           I can1 n= avg= max= sum_k= can2 … usb … (cycles; sum_k in 1024s)     what each interrupt but the tick event cost (hal_isr.h)
           L <leg> skips= slips= … (one per leg, six)
           <the console's last lines, as the core said them>
           LOG end

`parse_log(text)` -> {"reset", "boot", "boot2", "tick", "rx", "usb", "cpu", "starve", "iwdg", "isr", "legs", "history"} (`isr`: {"can1"|"can2"|"usb": {n, avg, max, sum_k}}). The numbers are ints (the
C's %lu/%ld), the per-leg fields are the raw text of each `key=value` (their lists stay strings). Fields the emulator does not model read 0.
Pinned by the format strings in fw_diag.c: a change there is a change here."""

from __future__ import annotations

import re

_P = re.compile(
    r"^P tick n=(\d+) avg=(\d+) max=(\d+) rx n=(\d+) avg=(\d+) max=(\d+) usb n=(\d+) max=(\d+) \(cycles; 170 MHz\) "
    r"cpu: (\d+) of (\d+) ON samples \(1 kHz\) in an interrupt handler, main loop starved 30 ms or more: (\d+) times, "
    r"longest (\d+) ms, iwdg pr=(\d+) rlr=(\d+)$"
)
_I = re.compile(
    r"^I "
    + " ".join(rf"{k} n=(\d+) avg=(\d+) max=(\d+) sum_k=(\d+)" for k in ("can1", "can2", "usb"))
    + r" \(cycles; sum_k in 1024s\)$"
)
_L = re.compile(r"^L (\d+) (.*)$")


def _isr(rest: list[str]) -> tuple[dict, list[str]]:
    """The optional I line at the head of `rest` -> ({source: {n, avg, max, sum_k}}, the lines after it); no I line: ({}, rest)."""
    if not rest or not rest[0].startswith("I "):
        return {}, rest
    g = _I.match(rest[0])
    if g is None:
        raise ValueError(f"I line not in the format fw_diag.c writes: {rest[0]!r}")
    v = [int(x) for x in g.groups()]
    return {
        k: dict(zip(("n", "avg", "max", "sum_k"), v[4 * q : 4 * q + 4], strict=True))
        for q, k in enumerate(("can1", "can2", "usb"))
    }, rest[1:]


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
    out["isr"], rest = _isr(rest)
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


# ---- what the interrupts cost: the readings of `parse_log` as counts, their shares, and the difference of two ----

SOURCES = (
    "tick",
    "can1",
    "can2",
    "usb",
)  # the interrupt sources the board counts: the tick event (TIM2) and the three of hal_isr.h
SINCE_BOOT = (
    "the counters run from the boot: two readings of one boot subtract, a reboot between them leaves only the second"
)


def irq_counts(parsed: dict) -> dict:
    """The interrupt cost of one `parse_log` -> {"n": {source: handlers run}, "cycles": {source: summed handler cycles}, "max": {source: worst one},
    "cpu": {on_irq, on}} (the P line's sampled cpu share). The tick's sum is n x avg (the P line gives the mean), the others' sum_k x 1024 (so each
    is known to 1024 cycles). ValueError when the I line is not there: the board runs the firmware from before it (a flash brings it)."""
    isr = parsed["isr"]
    if not isr:
        raise ValueError(
            "no I line in this LOG!: the firmware is from before the interrupt counters (hal_isr.h); flash it to get them"
        )
    t = parsed["tick"]
    n = {"tick": t["n"], **{k: isr[k]["n"] for k in SOURCES[1:]}}
    cycles = {"tick": t["n"] * t["avg"], **{k: isr[k]["sum_k"] * 1024 for k in SOURCES[1:]}}
    mx = {"tick": t["max"], **{k: isr[k]["max"] for k in SOURCES[1:]}}
    return {"n": n, "cycles": cycles, "max": mx, "cpu": dict(parsed["cpu"]), "reset": parsed["reset"]}


def _pct(part: float, whole: float) -> float | None:
    return None if whole <= 0 else round(100.0 * part / whole, 2)


def irq_share(counts: dict) -> dict:
    """Counts -> {"total_cycles", "of_interrupt_time_pct": {source: its share of the four's cycles}, "vs_tick_pct": {source: its cycles over the tick event's},
    "sampled_irq_pct": the P line's on_irq/on, "n", "max"}. A share of nothing (no handler ran) is None, not 0."""
    cyc = counts["cycles"]
    total = sum(cyc.values())
    cpu = counts["cpu"]
    return {
        "total_cycles": total,
        "of_interrupt_time_pct": {k: _pct(cyc[k], total) for k in SOURCES},
        "vs_tick_pct": {k: _pct(cyc[k], cyc["tick"]) for k in SOURCES[1:]},
        "sampled_irq_pct": _pct(cpu["on_irq"], cpu["on"]),
        "n": counts["n"],
        "max": counts["max"],
    }


def irq_diff(before: dict, after: dict) -> dict:
    """Two `irq_counts` (before, after) -> the counts of the time between them (`max` is the worst since boot: a counter has no window).
    `restarted`: a count went down or the reset code changed, the board rebooted between them, so the second reading stands alone (SINCE_BOOT)."""
    rebooted = after["reset"] != before["reset"] or any(
        after[g][k] < before[g][k] for g in ("n", "cycles") for k in SOURCES
    )
    rebooted = rebooted or any(after["cpu"][k] < before["cpu"][k] for k in ("on_irq", "on"))
    if rebooted:
        return {**after, "restarted": True}
    sub = {g: {k: after[g][k] - before[g][k] for k in SOURCES} for g in ("n", "cycles")}
    return {
        **sub,
        "max": after["max"],
        "cpu": {k: after["cpu"][k] - before["cpu"][k] for k in ("on_irq", "on")},
        "reset": after["reset"],
        "restarted": False,
    }


def _p(x: float | None) -> str:
    return "-" if x is None else f"{x:g}%"


def irq_line(share: dict) -> str:
    """One line for a person: the share of each source in the interrupt time, the three over the tick event, the sampled cpu share, the worst handlers."""
    s, v = share["of_interrupt_time_pct"], share["vs_tick_pct"]
    return (
        f"interrupt time: {' '.join(f'{k} {_p(s[k])}' for k in SOURCES)} | over the tick event: {' '.join(f'{k} {_p(v[k])}' for k in SOURCES[1:])}"
        f" | sampled in a handler {_p(share['sampled_irq_pct'])} | worst (cycles): {' '.join(f'{k} {share["max"][k]}' for k in SOURCES)}"
    )
