"""design/method/report.py prints as ce37fe91^:design/run.mjs: integral values without
a fraction, toFixed's half-up rounding (not Python's half-even)."""

from design.method.report import report

SPEC = {"design": {"free": {"r": {}}, "boundary": {"beta": {}}},
        "fidelity": {"screen": {"dirs": 20, "refine": 3}, "certify": {"dirs": 200, "refine": 6}}}


def test_the_tables_print_as_the_js(capsys):
    row = {"design": {"r": 115.0, "beta": 9.1}, "sMin": 0.0625, "J": 1.25, "Q": 2.5}
    out = {"screen": [row], "certify": [{**row, "ub": 0.0625, "rays": 3, "rise": 1}], "pruned": [],
           "rayCount": {"run": {"certify": 4}, "reused": {}}, "boundViolations": [], "tied": [row],
           "pick": row, "wall": {"setup": 250, "screen": 1250, "total": 2750}, "cpuMs": 2500, "busyMs": 500}
    report(out, SPEC, "x/result.json")
    text = capsys.readouterr().out
    assert "  r 115  beta 9.1  sMin 0.063  J 1.250  Q 2.500\n" in text
    assert "(lowest bound 0.063, 3 certify rays on it, β_C 1 step above the screen's)" in text
    assert "wall 2.8 s (setup 0.3, screen 1.3), cpu 3 s (workers busy 1 s) -> x/result.json" in text
