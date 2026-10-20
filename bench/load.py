"""列印負載實驗（docs/hardware/servo42d-model.md §9 L2/L3）：每邊 n 枚拾圓硬幣。

用法：PYTHONPATH=. uv run python -u -m bench.load <port> <out_dir> <n> [block ...]
同一套協定對 n = 0,1,2… 各跑一次，raw 檔名帶 n（n{n}_{block}__{test}.json.gz），與空載的
`2026-10-17-servo42d-id3` 同名測試逐一可比（同 PID [1024,10,0,0]、同 vFOC 模式）。

- accel：F6 acc=0 起步 → 起步瞬間的峰值角加速度 α_max（ω≈0，風阻為零）；電流 1/2/3 A。
- steps / track：L3 帶負載重擬伺服模型。
轉速上限 500 RPM：acc=0 起步會超越 ~50%，杯壁離心力限制（§9）；所有 n 用同一上限以便橫向比較。
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

from . import tests as T
from .bridge import Bridge
from .campaign import ORIG, TRACK_LITE, Block, Cfg, Test, configure, restore, save
from .servo import MODE_MAX_RPM, Servo

STEP_RPM = 500  # τ(ω)：在基準轉速上再加 500 RPM 的 acc=0 階躍（超越 ~50% → 峰值 ≤ 1750 RPM，n≤2 時杯壁 ~25 N）
TW_BASES = (0, 500, 1000)
RPM_CAP = 500  # acc=0 起步速度超越 ~50% → 峰值 ~750 RPM（每枚硬幣離心力 ~3.5 N）
ACCEL = [(RPM_CAP, 0)] * 6  # 正負交替；起步 α 與指令轉速無關（n=0 實測 500/1000 RPM 相同）


def speed_torque(s: Servo, bases: tuple[int, ...] = TW_BASES, step=STEP_RPM, reps: int = 2, hold: float = 0.5):
    """τ(ω)：以 acc=240 緩升到基準轉速 → 穩定 → acc=0 上階躍 +step（測加速轉矩）→ 穩定 → acc=0 下階躍回基準
    （測減速轉矩）。斜坡斜率 × J_total = 該轉速區間的可用轉矩（反電動勢使高速轉矩下降）。正反轉交替。"""
    with T.Rec(s) as r:
        for rep in range(reps):
            sg = 1 if rep % 2 == 0 else -1
            for b in bases:
                if b:
                    s.speed(sg * b, 240, label=f"tw:{sg * b}:base")
                    time.sleep(b * 16 * 50e-6 + hold)
                s.speed(sg * (b + step), 0, label=f"tw:{sg * b}:up:{sg * (b + step)}")
                time.sleep(hold)
                if b:
                    s.speed(sg * b, 0, label=f"tw:{sg * b}:down:{sg * b}")
                    time.sleep(hold)
                s.speed_stop(200)
                time.sleep((b + step) * 56 * 50e-6 + 0.4)
    return r.cap, {"bases": list(bases), "step": step, "reps": reps, "hold": hold}


def blocks() -> list[Block]:
    out: list[Block] = [("tw_3000", Cfg(mode=5, ma=3000, vfoc=ORIG["vfoc"]), [("speed_torque", speed_torque)]),
           ("tw_2000", Cfg(mode=5, ma=2000, vfoc=ORIG["vfoc"]), [("speed_torque", speed_torque)])]
    for ma in (3000, 2000, 1000):
        tests: list[tuple[str, Test]] = [("accel", lambda s: T.accel(s, ACCEL, hold=0.25))]
        if ma == 3000:
            tests = [("static", lambda s: T.static(s, 1.5))] + tests + [
                ("steps", lambda s: T.steps(s, RPM_CAP, 0, (2, 10, 45, 180), 2)),
                ("track", lambda s: T.track(s, TRACK_LITE, rpm=RPM_CAP))]
        out.append((f"vfoc_{ma}_r{RPM_CAP}", Cfg(mode=5, ma=ma, vfoc=ORIG["vfoc"]), tests))
    return out


def main(port: str, out: str, n: int, only: list[str]):
    out_dir = Path(out)
    (out_dir / "raw").mkdir(parents=True, exist_ok=True)
    logf = open(out_dir / "load.log", "a")

    def log(msg):
        line = f"{time.strftime('%H:%M:%S')} n={n} {msg}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    br = Bridge(port)
    s = Servo(br, 3)
    try:
        snap = out_dir / f"config_n{n}_before.json"
        if not snap.exists():
            json.dump(s.snapshot(), open(snap, "w"), indent=1)
        for name, cfg, tests in blocks():
            if only and not any(o in name for o in only):
                continue
            log(f"== block {name} {cfg}")
            configure(s, cfg)
            for tname, fn in tests:
                f = out_dir / "raw" / f"n{n}_{name}__{tname}.json.gz"
                if f.exists():
                    log(f"   skip {tname} (exists)")
                    continue
                t0 = time.time()
                try:
                    bus0 = br.status()
                    cap, meta = fn(s)
                    meta.update(coins_per_side=n, mode_max_rpm=MODE_MAX_RPM[cfg["mode"]], bus=[bus0, br.status()])
                    save(f, cap, meta, cfg, t0)
                    st = s.stalled(), s.err(), br.status()
                    log(f"   {tname}: {time.time() - t0:.1f}s frames={len(cap.frames)} "
                        f"to={len(cap.timeouts)} err={len(cap.errors)} stall/poserr/bus={st}")
                except Exception:
                    log(f"!! {tname} failed\n{traceback.format_exc()}")
                    s.safe_stop()
                    s.enable(True)
    except KeyboardInterrupt:
        log("interrupted")
    finally:
        try:
            restore(s, log)
            json.dump(s.snapshot(), open(out_dir / f"config_n{n}_after.json", "w"), indent=1)
        finally:
            br.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4:])
