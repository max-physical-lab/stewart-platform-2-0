"""SERVO42D 全面特性化：模式 × 電流 × PID × 指令 × acc × 細分。

用法：PYTHONPATH=. uv run python -m bench.campaign <port> <out_dir> [block ...]
每個測試的原始資料寫成 <out_dir>/raw/<block>__<test>.json.gz（幀、送出、逾時、錯誤、參數）。
結束（含例外/中斷）一律回到原始設定：config_original.json 由執行前快照取得。
"""
from __future__ import annotations

import gzip
import json
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from . import tests as T
from . import tests2 as T2
from .bridge import Bridge, Capture
from .servo import MODE_MAX_RPM, Servo

PID = tuple[int, int, int, int]


class Cfg(TypedDict):
    mode: int
    ma: int
    micro: NotRequired[int]
    vfoc: NotRequired[PID]
    close: NotRequired[PID]


class Orig(TypedDict):
    mode: int
    ma: int
    micro: int
    vfoc: PID
    close: PID


Test = Callable[[Servo], tuple[Capture, dict[str, Any]]]
Block = tuple[str, Cfg, list[tuple[str, Test]]]

ORIG = Orig(mode=5, ma=3000, micro=16, vfoc=(1024, 10, 0, 0), close=(200, 80, 250, 300))
ORIG_RAW35 = 6431           # 原始零點的物理位置（0x35，不受 0x92 影響）
TRACK_FULL = [(0.5, 10), (1, 10), (2, 10), (5, 10), (10, 10), (15, 10), (20, 10), (30, 5),
              (1, 45), (2, 45), (5, 45)]
TRACK_LITE = [(1, 10), (5, 10), (10, 10), (20, 10)]
STEP_LITE = (0.5, 2, 10, 45)
VFOC_SPEEDS = [1, 2, 5, 10, 30, 100, 300, 600, 1000, 1500, 2000, 2500, 3000]


def vfoc_full() -> list[tuple[str, Test]]:
    return [
        ("latency", lambda s: T.latency(s)),
        ("static", lambda s: T.static(s, 2.0)),
        ("steps_3000_acc0", lambda s: T.steps(s, 3000, 0)),
        ("steps_1000_acc0", lambda s: T.steps(s, 1000, 0, (2, 10, 45, 180), 1)),
        ("steps_300_acc0", lambda s: T.steps(s, 300, 0, (2, 10, 45, 180), 1)),
        ("steps_3000_acc240", lambda s: T.steps(s, 3000, 240, (2, 10, 45, 180), 1)),
        ("repeat", lambda s: T.repeat(s)),
        ("speed_sweep", lambda s: T.speed_sweep(s, VFOC_SPEEDS, 250)),
        ("accel", lambda s: T.accel(s, [(1000, 0), (2000, 0), (3000, 0), (1000, 255), (1000, 252),
                                         (1000, 248), (1000, 240), (1000, 230), (1000, 200), (3000, 250)])),
        ("coast", lambda s: T.coast(s)),
        ("track", lambda s: T.track(s, TRACK_FULL)),
        ("track_acc_limited", lambda s: T.track(s, TRACK_LITE, rpm=600, acc=240)),
        ("commands_ms16", lambda s: T.commands(s, 16)),
        ("interrupt", lambda s: T.interrupt(s)),
        ("slow_ms16_5rpm", lambda s: T.sweep_slow(s, 16, 5)),
    ]


def lite(rpm: int, speeds: list[int] | None = None, accs: list[tuple[int, int]] | None = None,
         track_rpm: int | None = None) -> list[tuple[str, Test]]:
    out: list[tuple[str, Test]] = [("static", lambda s: T.static(s, 2.0)),
           ("steps", lambda s: T.steps(s, rpm, 0, STEP_LITE)),
           ("repeat", lambda s: T.repeat(s, reps=2)),
           ("track", lambda s: T.track(s, TRACK_LITE, rpm=track_rpm or rpm))]
    if speeds:
        out.append(("speed_sweep", lambda s: T.speed_sweep(s, speeds, 250)))
    if accs:
        out.append(("accel", lambda s: T.accel(s, accs)))
    return out


def _slow_at(m):
    return lambda s: T2.slow_at_microstep(s, m)


def micro_tests() -> list[tuple[str, Test]]:
    # 細分相關測試改在 vfoc_3000_extra / *_micro block 以 tests2 真正設定 0x84 後執行
    return [("slow_ms16_10rpm", lambda s: T.sweep_slow(s, 16, 10))]


OPEN_SPEEDS = [1, 5, 10, 30, 100, 200, 300, 400, 500, 600]
CLOSE_SPEEDS = [1, 5, 10, 30, 100, 300, 600, 1000, 1500, 2000]


def blocks() -> list[Block]:
    b: list[Block] = [("vfoc_3000_P1024-10-0-0", Cfg(mode=5, ma=3000, vfoc=ORIG["vfoc"]), vfoc_full())]
    for pid in [(220, 100, 270, 320), (1024, 0, 0, 0), (512, 0, 0, 0), (256, 0, 0, 0),
                (1024, 100, 0, 0), (1024, 0, 270, 0), (1024, 0, 0, 320)]:
        b.append((f"vfoc_3000_P{'-'.join(map(str, pid))}", Cfg(mode=5, ma=3000, vfoc=pid), lite(3000)))
    for ma in (1000, 2000):
        b.append((f"vfoc_{ma}_P1024-10-0-0", Cfg(mode=5, ma=ma, vfoc=ORIG["vfoc"]),
                  lite(3000, [1000, 2000, 2500, 3000], [(1000, 0), (3000, 0), (3000, 250)])))
    b.append(("vfoc_3000_micro", Cfg(mode=5, ma=3000, vfoc=ORIG["vfoc"]), micro_tests()))
    b.append(("vfoc_3000_extra", Cfg(mode=5, ma=3000, vfoc=ORIG["vfoc"]),
              [("coast_current0", lambda s: T.coast_current(s, 3000)), ("frame_offset", lambda s: T.frame_offset(s)),
               ("microstep_units", lambda s: T2.microstep_units(s)), ("coast_probe", lambda s: T2.coast_probe(s))]))
    slow_m = [(f"slow_ms{m}_10rpm", _slow_at(m)) for m in (16, 64, 128)]
    b.append(("open_1500_micro", Cfg(mode=3, ma=1500), [("microstep_units", lambda s: T2.microstep_units(s))] + slow_m))
    b.append(("vfoc_3000_micro", Cfg(mode=5, ma=3000, vfoc=ORIG["vfoc"]), slow_m))
    lows = [10, 20, 40, 70, 100, 150, 200, 300, 500]
    b.append(("vfoc_mincurrent", Cfg(mode=5, ma=3000, vfoc=ORIG["vfoc"]),
              [("min_current", lambda s: T2.min_current(s, lows, [100, 1000, 2000, 3000], 3000))]))
    b.append(("open_mincurrent", Cfg(mode=3, ma=1500),
              [("min_current", lambda s: T2.min_current(s, lows, [60, 200, 400], 1500))]))
    for ma in (1000, 2000):
        t = lite(1500, CLOSE_SPEEDS, [(1000, 0), (1500, 0), (1000, 250), (1000, 240)])
        t += [("commands_ms16", lambda s: T.commands(s, 16)), ("interrupt", lambda s: T.interrupt(s))]
        b.append((f"close_{ma}", Cfg(mode=4, ma=ma), t))
    for ma in (800, 1500, 2000):
        t = lite(400, OPEN_SPEEDS, [(400, 0), (400, 250), (400, 240), (600, 240)])
        t += [("steps_acc240", lambda s: T.steps(s, 400, 240, STEP_LITE)),
              ("commands_ms16", lambda s: T.commands(s, 16)),
              ("interrupt", lambda s: T.interrupt(s))]
        if ma == 1500:
            t += micro_tests()
        b.append((f"open_{ma}", Cfg(mode=3, ma=ma), t))
    return b


def configure(s: Servo, cfg: Cfg):
    s.safe_stop()
    s.set_mode(cfg["mode"])
    s.set_current(cfg["ma"])
    s.set_microstep(cfg.get("micro", 16))
    s.set_pid(0x96, *cfg.get("vfoc", ORIG["vfoc"]))
    s.set_pid(0x97, *cfg.get("close", ORIG["close"]))
    s.enable(True)
    time.sleep(0.3)


def restore(s: Servo, log):
    s.safe_stop()
    configure(s, Cfg(mode=ORIG["mode"], ma=ORIG["ma"], micro=ORIG["micro"]))
    raw = s.raw35()
    if raw is not None:
        d = (ORIG_RAW35 - raw + 8192) % 16384 - 8192
        s.f4(d, 100, 200, label="restore")
        time.sleep(1.0 + abs(d) / 16384 * 0.6)
        s.zero()
    log(f"restored; raw35 before={raw} now={s.raw35()} pos={s.pos()} bus={s.br.status()}")


def save(path: Path, cap: Capture, meta: dict, cfg: Cfg, t0: float):
    doc = {"meta": meta, "cfg": cfg, "t_wall": [t0, time.time()], "frames": cap.frames,
           "sends": cap.sends, "timeouts": cap.timeouts, "errors": cap.errors}
    with gzip.open(path, "wt") as f:
        json.dump(doc, f)


def main(port: str, out: str, only: list[str]):
    out_dir = Path(out)
    (out_dir / "raw").mkdir(parents=True, exist_ok=True)
    logf = open(out_dir / "campaign.log", "a")

    def log(msg):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        logf.write(line + "\n"); logf.flush()

    br = Bridge(port)
    s = Servo(br, 3)
    try:
        for name, cfg, tests in blocks():
            if only and not any(o in name for o in only):
                continue
            log(f"== block {name} {cfg}")
            try:
                configure(s, cfg)
            except Exception as e:
                log(f"!! configure failed: {e}")
                continue
            for tname, fn in tests:
                f = out_dir / "raw" / f"{name}__{tname}.json.gz"
                if f.exists():
                    log(f"   skip {tname} (exists)")
                    continue
                t0 = time.time()
                try:
                    bus0 = br.status()
                    cap, meta = fn(s)
                    meta["mode_max_rpm"] = MODE_MAX_RPM[cfg["mode"]]
                    meta["bus"] = [bus0, br.status()]
                    save(f, cap, meta, cfg, t0)
                    st = s.stalled(), s.err(), br.status()
                    log(f"   {tname}: {time.time() - t0:.1f}s frames={len(cap.frames)} "
                        f"to={len(cap.timeouts)} err={len(cap.errors)} stall/poserr/bus={st}")
                    if st[0] == 1:
                        s.send(0x3D); time.sleep(0.1)
                        log("   stall released")
                except Exception:
                    log(f"!! {tname} failed\n{traceback.format_exc()}")
                    s.safe_stop()
                    s.enable(True)
    except KeyboardInterrupt:
        log("interrupted")
    finally:
        try:
            restore(s, log)
            json.dump(s.snapshot(), open(out_dir / "config_final.json", "w"), indent=1)
        finally:
            br.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
