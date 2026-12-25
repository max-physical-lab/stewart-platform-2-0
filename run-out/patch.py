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
sub("            f = await frame_where(ws, lambda f: fresh(f, since) and f[", """            import os, subprocess
            when, who, dur = os.environ["STALL"].split(":")
            if when == "go":
                await until(lambda: type(live.session.host.mode).__name__ == "Go", 120)
                await asyncio.sleep(1.0)
            elif when == "enable":
                await until(lambda: live.session.status().state == "enabling", 120)
            else:
                await until(lambda: live.recal.step == "home", 120)
            if who == "daemon":
                pid = int(subprocess.check_output(["pgrep", "-P", str(os.getpid()), "-f", "sp2-daemon"], text=True).split()[0])
            else:
                pid = os.getpid() if who == "hub" else live.session.emulator.proc.pid
            print("DIAG STALL", when, who, dur, live.session.status().state)
            subprocess.Popen(["sh", "-c", f"kill -STOP {pid}; sleep {dur}; kill -CONT {pid}"])
            f = await frame_where(ws, lambda f: fresh(f, since) and f[""")
sub('            print("DIAG", cam.calls', """            print("DIAG LOG", [{k: v for k, v in e.items() if k in ("t", "kind", "state", "was", "cause", "action", "message", "why", "reason", "mode", "outcome")} for e in list(live.session.log.ring) if e["kind"] not in ("health", "esp", "rt_open", "g474_boot")][-45:])
            print("DIAG", cam.calls""")
p.write_text(s)
