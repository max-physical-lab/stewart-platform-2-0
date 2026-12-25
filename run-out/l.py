
from pathlib import Path
p = Path("host/emu/emulator.py"); s = p.read_text()
a = """                emu.command(line)
"""
assert s.count(a) == 1
p.write_text(s.replace(a, "                time.sleep(0.05)\n" + a))
