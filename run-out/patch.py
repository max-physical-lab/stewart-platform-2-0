from pathlib import Path
def sub(path, pairs):
    p = Path(path); s = p.read_text()
    for a, b in pairs:
        assert s.count(a) == 1, (path, s.count(a), a)
        s = s.replace(a, b)
    p.write_text(s)
sub("host/emu/drivelink.py", [
("class DriveLink:\n", '''def _tr(*row):
    import os
    with open(f"/tmp/trace-{os.getppid()}", "a") as f:
        print(*row, file=f)


class DriveLink:
'''),
('''        self.log.append((t, self.leg, "f5", target, speed_rpm, acc))
''', '''        self.log.append((t, self.leg, "f5", target, speed_rpm, acc))
        if self.leg == 4:
            _tr("f5", round(t, 4), round(math.degrees(target - self.count_off - self.live_off - self._d.theta) / 16, 4), self._d.phase_off is not None, self.one_phase)
'''),
('''        self.log.append((t, self.leg, "f3", on))
''', '''        self.log.append((t, self.leg, "f3", on))
        if self.leg == 4:
            _tr("f3", round(t, 4), bool(on), self._d.phase_off is not None, self.one_phase, "enabled", bool(self._d.enabled), "next", self._d.phase_next is not None, "takes", self.takes("f3"))
'''),
])
HELP = '''

def _trace():
    import os
    from pathlib import Path
    out, seg = [], None
    for r in (x.split() for x in Path(f"/tmp/trace-{os.getpid()}").read_text().splitlines()):
        if r[0] == "f3":
            if seg:
                out.append(seg)
            out.append(" ".join(r))
            seg = None
        else:
            lag = abs(float(r[2]))
            if seg is None:
                seg = {"from": float(r[1]), "to": 0.0, "max_lag": 0.0, "one_phase_now": set(), "left": 0}
            seg["to"] = float(r[1])
            seg["max_lag"] = max(seg["max_lag"], lag)
            seg["one_phase_now"].add(r[3])
            seg["left"] = r[4]
    return [*out, seg]
'''
import sys

sub("host/emu/world.py", [("            dv.one_phase = k\n", """            dv.one_phase = k
            from .drivelink import _tr
            _tr("f3", round(self.p.t, 4), "ONE_PHASE_ASKED", k)
""")])
sub("tests/test_recalibrate.py", [("""                await until(lambda: live.session.status().state == "fault", 60)
""", """                try:
                    await until(lambda: live.session.status().state == "fault", 25)
                    print("DIAG fault", _trace()[-14:-8])
                    return
                except AssertionError:
                    st = live.session.status()
                    print("DIAG RED", st.state, st.drives, st.fault, _trace()[-8:])
                    print("DIAG LOG", [{k: v for k, v in e.items() if k in ("t", "kind", "state", "was", "drives", "action", "message", "why", "error", "reason", "code", "fault")} for e in list(live.session.log.ring)[-30:]])
                    try:
                        print("DIAG REFUSED", await next_msg(ws, "refused", 20.0))
                    except AssertionError as e:
                        print("DIAG REFUSED none", e)
                    raise
"""),
    ("class Camera:\n", HELP.strip("\n") + "\n\n\nclass Camera:\n")])
