from pathlib import Path
p = Path("tests/test_recalibrate.py"); s = p.read_text()
a = '''                await until(lambda: live.session.status().state == "fault", 60)
                assert "leg 4'''
assert s.count(a) == 1, s.count(a)
b = '''                t_en = time.monotonic()
                seen, states = [], []
                def look():
                    st = live.session.status()
                    if not states or states[-1][1:] != (st.state, st.fault):
                        states.append((round(time.monotonic() - t_en, 2), st.state, st.fault))
                    return st.state == "fault"
                async def drain():
                    while True:
                        r = await ws.receive()
                        if r.type.name != "TEXT":
                            seen.append(("ws", r.type.name)); return
                        d = json.loads(r.data)
                        if d.get("type") != "frame":
                            seen.append((round(time.monotonic() - t_en, 2), str(d)[:400]))
                dr = asyncio.create_task(drain())
                try:
                    await until(look, 60)
                except AssertionError:
                    raise AssertionError(f"DIAG states {states} msgs {seen[:25]}") from None
                finally:
                    print("DIAG", states, seen[:25])
                    dr.cancel()
                assert "leg 4'''
p.write_text(s.replace(a, b))
