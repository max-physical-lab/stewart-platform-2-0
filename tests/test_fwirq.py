"""The interrupt readout (host/client/fwirq.py over host/link/fwdiag.py): shares and differences of LOG! readings, from texts in the format fw_diag.c writes."""

import json

import pytest

from host.client import fwirq
from host.emu.applib import AppC
from host.link import fwdiag


def mixed_stream(reset: int = 3, ticks: int = 40) -> tuple[bytes, str]:
    """(the pipe's bytes: STATUS frames, then the LOG! answer among them), and the answer's text as the core wrote it."""
    app = AppC(0.0, reset=reset)
    for k in range(ticks):
        app.run(0.005 * k)
    app.rx(0.2, b"LOG!\n")
    raw = app.up_bytes()
    text = raw[raw.rindex(b"N |reset=") :].decode("ascii")  # (the boot note is empty on the emulator)
    return raw, text


def test_the_interrupt_costs_are_parsed_from_the_i_line():
    """#796/#632: LOG!'s I line (what FDCAN1, FDCAN2 and USB cost, hal_isr.h) is in the parse, and the legs after it still are."""
    _, text = mixed_stream()
    got = fwdiag.parse_log(text)
    assert set(got["isr"]) == {"can1", "can2", "usb"} and set(got["isr"]["can1"]) == {"n", "avg", "max", "sum_k"}
    assert len(got["legs"]) == 6 and got["complete"]  # (the emulator has no handlers: its counts read 0)
    with pytest.raises(ValueError, match="I line"):
        fwdiag.parse_log(text.replace("\nI can1 ", "\nI can1 x "))


def log(
    tick=(1000, 4000, 9000),
    can=((500, 800, 3000, 400), (500, 800, 3000, 400), (100, 500, 2000, 50)),
    irq=30,
    on=1000,
    reset=0,
    end=True,
):
    """A LOG! text with the given counters: tick (n, avg, max); per can1/can2/usb (n, avg, max, sum_k)."""
    p = (
        f"P tick n={tick[0]} avg={tick[1]} max={tick[2]} rx n=0 avg=0 max=0 usb n=0 max=0 (cycles; 170 MHz) "
        f"cpu: {irq} of {on} ON samples (1 kHz) in an interrupt handler, main loop starved 30 ms or more: 0 times, longest 0 ms, iwdg pr=0 rlr=0"
    )
    i = (
        "I "
        + " ".join(
            f"{k} n={c[0]} avg={c[1]} max={c[2]} sum_k={c[3]}"
            for k, c in zip(("can1", "can2", "usb"), can, strict=True)
        )
        + " (cycles; sum_k in 1024s)"
    )
    return f"N |reset={reset}\nM \n{p}\n{i}\n" + ("LOG end\n" if end else "")


def counts(text: str) -> dict:
    return fwdiag.irq_counts(fwdiag.parse_log(text))


def test_shares_are_each_sources_cycles_over_the_sum():
    c = counts(log())
    assert c["cycles"] == {"tick": 4_000_000, "can1": 409_600, "can2": 409_600, "usb": 51_200}
    s = fwdiag.irq_share(c)
    assert s["total_cycles"] == 4_870_400
    assert s["of_interrupt_time_pct"]["tick"] == pytest.approx(82.13, abs=0.01)
    assert s["of_interrupt_time_pct"]["can1"] == pytest.approx(8.41, abs=0.01)
    assert s["vs_tick_pct"] == {"can1": 10.24, "can2": 10.24, "usb": 1.28}
    assert s["sampled_irq_pct"] == 3.0
    assert s["max"]["tick"] == 9000
    assert sum(v for v in s["of_interrupt_time_pct"].values()) == pytest.approx(100.0, abs=0.02)


def test_the_line_says_every_source():
    line = fwdiag.irq_line(fwdiag.irq_share(counts(log())))
    assert (
        "tick 82.13%" in line
        and "can1 8.41%" in line
        and "usb 1.05%" in line
        and "sampled in a handler 3%" in line
        and "worst (cycles): tick 9000" in line
    )


def test_a_log_without_the_i_line_says_to_flash():
    old = log().replace("I can1", "X can1")  # (the I line gone: the firmware before hal_isr.h)
    old = "\n".join(ln for ln in old.split("\n") if not ln.startswith("X "))
    with pytest.raises(ValueError, match="flash"):
        counts(old)


def test_nothing_ran_is_none_not_zero():
    s = fwdiag.irq_share(counts(log(tick=(0, 0, 0), can=((0, 0, 0, 0),) * 3, irq=0, on=0)))
    assert (
        s["of_interrupt_time_pct"]["tick"] is None and s["vs_tick_pct"]["usb"] is None and s["sampled_irq_pct"] is None
    )


def test_the_emulated_core_reads_without_error():
    _, text = mixed_stream()
    s = fwdiag.irq_share(
        counts(text)
    )  # (the emulator does not model the interrupts: its counters read what it models, here all the same format)
    assert set(s["of_interrupt_time_pct"]) == set(fwdiag.SOURCES)


def test_a_diff_is_the_time_between_two_readings():
    a = counts(log())
    b = counts(
        log(
            tick=(3000, 4000, 9500),
            can=((1500, 800, 3500, 1200), (500, 800, 3000, 400), (100, 500, 2000, 50)),
            irq=90,
            on=3000,
        )
    )
    d = fwdiag.irq_diff(a, b)
    assert d["restarted"] is False
    assert d["n"]["tick"] == 2000 and d["n"]["can1"] == 1000
    assert d["cycles"] == {"tick": 8_000_000, "can1": 819_200, "can2": 0, "usb": 0}
    assert d["cpu"] == {"on_irq": 60, "on": 2000}
    assert d["max"]["tick"] == 9500  # (a worst since boot: the later reading's)
    s = fwdiag.irq_share(d)
    assert s["vs_tick_pct"] == {"can1": 10.24, "can2": 0.0, "usb": 0.0}


def test_a_reboot_between_readings_is_flagged_and_stands_alone():
    a = counts(log(reset=0))
    b = counts(log(tick=(10, 4000, 5000), can=((1, 1, 1, 1),) * 3, reset=3, irq=1, on=10))
    d = fwdiag.irq_diff(a, b)
    assert d["restarted"] is True and d["n"]["tick"] == 10
    c = counts(log(tick=(5, 4000, 5000), reset=0))  # (the same reset code, but the counts went down)
    assert fwdiag.irq_diff(a, c)["restarted"] is True


def run_cli(capsys, *argv):
    with pytest.raises(SystemExit) as e:
        fwirq.main(list(argv))
    out, err = capsys.readouterr()
    return e.value.code, json.loads(out.strip().splitlines()[-1]), err


def test_cli_from_text_then_diff_of_saved_readings(tmp_path, capsys):
    t1, t2 = tmp_path / "a.txt", tmp_path / "b.txt"
    t1.write_text(log())
    t2.write_text(
        log(
            tick=(2000, 4000, 9000),
            can=((900, 800, 3000, 700), (500, 800, 3000, 400), (100, 500, 2000, 50)),
            irq=60,
            on=2000,
        )
    )
    s1, s2 = tmp_path / "before.json", tmp_path / "after.json"
    # (a success returns; only a failed document leaves the process)
    fwirq.main(["--text", str(t1), "--save", str(s1)])
    out, err = capsys.readouterr()
    doc = json.loads(out)
    assert (
        doc["ok"]
        and doc["verb"] == "fw irq"
        and doc["result"]["share"]["of_interrupt_time_pct"]["tick"] == pytest.approx(82.13, abs=0.01)
    )
    assert err.strip() == doc["result"]["line"]
    assert json.loads(s1.read_text())["counts"]["n"]["tick"] == 1000
    fwirq.main(["--text", str(t2), "--save", str(s2)])
    capsys.readouterr()
    fwirq.main(["--diff", str(s1), str(s2)])
    doc = json.loads(capsys.readouterr().out)
    assert doc["result"]["restarted"] is False and doc["result"]["share"]["n"]["tick"] == 1000
    fwirq.main(["--diff", str(t1), str(t2)])  # (two LOG! texts work as well as saved readings)
    assert json.loads(capsys.readouterr().out)["result"]["share"]["n"]["can1"] == 400


def test_cli_without_an_i_line_is_a_refusal_naming_the_flash(tmp_path, capsys):
    t = tmp_path / "old.txt"
    t.write_text("\n".join(ln for ln in log().split("\n") if not ln.startswith("I ")))
    code, doc, _ = run_cli(capsys, "--text", str(t))
    assert code == 2 and doc["error"]["code"] == "refused" and "flash" in doc["error"]["message"]


def test_cli_reads_a_hub(monkeypatch, capsys):
    seen = {}

    class Fake:
        def __init__(self, url, timeout):
            seen["url"] = url

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def ask(self, msg, timeout=10.0):
            seen["msg"] = msg
            return {"text": log(), "complete": True, "wait": 1.0}

    monkeypatch.setattr(fwirq, "Client", Fake)
    fwirq.main(["--hub", "emu:9"])
    doc = json.loads(capsys.readouterr().out)
    assert seen == {"url": "http://127.0.0.1:9", "msg": {"type": "fw", "action": "log", "wait": 1.0}}
    assert doc["ok"] and doc["result"]["complete"] is True
