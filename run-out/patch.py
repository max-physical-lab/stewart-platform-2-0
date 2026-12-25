
import pathlib, subprocess
new = pathlib.Path("tests/test_session_rec.py").read_text()
old = subprocess.run(["git","show","623397365:tests/test_session_rec.py"],capture_output=True,text=True,check=True).stdout
mark = "    await off_loop(lambda: cl.command(routine_cmd(params={"
for name, s in (("old", old), ("new", new)):
    assert s.count(mark) == 1, name
    held = s.replace(mark, "    import asyncio\n    t0 = live.session.host.t\n    await until(lambda: live.session.host.t > t0 + 7.0, 60)\n" + mark)
    pathlib.Path(f"tests/test_zz_held_{name}.py").write_text(held)
