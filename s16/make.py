"""Write the faults that need a hand edit on today's code."""
import pathlib, subprocess
E = {
 "S48": ("host/served/realscripts.py", "        watch.work.end(certify.STOP_CAME)\n", "        pass\n"),
 "S55": ("host/served/realpark.py", "            if live.stops.came_since(epoch):\n                return\n            why =", "            why ="),
 "S56": ("host/served/realpark.py", "                if session.host.mode is not go:  # another mode came since the pose was read: its drives stay on\n                    return\n", ""),
 "S58": ("host/served/idlepark.py", "            self.pinned = STOPPED\n", ""),
 "S59": ("host/served/idlepark.py", "                self.pin(STOPPED)\n", "                pass\n"),
}
for n, (f, a, b) in E.items():
    p = pathlib.Path(f); s = p.read_text(); assert s.count(a) == 1, (n, s.count(a))
    p.write_text(s.replace(a, b))
    pathlib.Path(f"s16/{n}.patch").write_text(subprocess.check_output(["git", "diff", "--", f], text=True))
    p.write_text(s)
