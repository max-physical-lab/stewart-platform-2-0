from pathlib import Path
p = Path("tests/test_recalibrate.py"); s = p.read_text()
def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a)
    s = s.replace(a, b)
sub("            cam.looks = [turns, at_pose]\n", '''            notes = []
            def noted(look):
                def go_(world, machine):
                    pose = live.session.host.measured()
                    got = look(world, machine)
                    notes.append((look.__name__, round(time.perf_counter() - t00, 2), live.session.status().state, [round(float(x), 2) for x in np.asarray(pose) - home], "held_back", live.recal._held_back, "moved", str(live.idle.moved), got[0]))
                    return got
                return go_
            t00 = time.perf_counter()
            cam.looks = [noted(turns), noted(at_pose)]
''')
sub("            assert cam.calls == 2\n", '''            print("DIAG", cam.calls, notes, "end", [round(float(x), 2) for x in np.asarray(pose) - home])
            assert cam.calls == 2
''')
p.write_text(s)
