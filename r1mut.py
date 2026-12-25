import pathlib, subprocess, sys

M = {
    1: ("host/served/recalibrate.py", 'if st.state != "on":\n            raise _End("failed", f"the level motion', 'if False:\n            raise _End("failed", f"the level motion'),
    2: ("host/served/recalibrate.py", "raise Refused(str(e), code=LOOK_STALE) from e", "raise"),
    3: ("host/served/recalibrate.py", 'if out.get("slipped"):', "if False:"),
    4: ("host/served/recalibrate.py", "if srec is None or realsessionrec.auto(srec):", "if srec is None:"),
    5: ("host/session/modegate.py", "level_stale=imucal.trim_why(doc, _history()),", "level_stale=None,"),
    6: ("host/session/modegate.py", "if hit is not None and hit[0] == key:\n        return hit[1]\n    entries", "if hit is not None:\n        return hit[1]\n    entries"),
    7: ("host/session/modegate.py", 'if mode != "balance" or snap.level_stale is None:', "if snap.level_stale is None:"),
    8: ("host/served/recalibrate.py", "lambda: rec._heard is None and rec.ticks() > 0,", "lambda: True,"),
    9: ("host/served/recalibrate.py", "if cfg is None and not simulated:", "if False:"),
}
tests = [sys.argv[1]]
for i in map(int, sys.argv[2:]):
    f, a, b = M[i]
    p = pathlib.Path(f)
    src = p.read_text()
    assert src.count(a) == 1, (i, src.count(a))
    p.write_text(src.replace(a, b))
    out = []
    try:
        rc = 0
        for t in tests:
            r = subprocess.run(["sh", "tools/test-one.sh", t, "-k", "level"], capture_output=True, text=True, timeout=280)
            out.append(r.stdout[-1500:] + r.stderr[-800:])
            rc = rc or r.returncode
    finally:
        p.write_text(src)
    print(f"mutant {i}: {'SURVIVED' if rc == 0 else 'killed'} rc={rc}", flush=True)
    print("\n".join(out))
