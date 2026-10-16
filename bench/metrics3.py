"""保護實驗的時間軸解碼：位置/速度 + 每個狀態回覆 + 帶標籤的指令，全部用板上時戳。"""
from __future__ import annotations

import numpy as np

from .metrics import CPR, rpm


def states(d):
    """回傳 {code: [(t, value)]}：0x39 int32、0x3E/0x3A/0xF1 uint8、0x83 讀回 mA。"""
    out = {}
    t0 = d["t0"]
    for t, _, h in d["frames"]:
        b = bytes.fromhex(h)
        c = b[0]
        tt = (t - t0) / 1e6
        if c == 0x39 and len(b) == 6:
            out.setdefault("err39", []).append((tt, int.from_bytes(b[1:5], "big", signed=True)))
        elif c in (0x3E, 0x3A, 0xF1) and len(b) == 3:
            out.setdefault({0x3E: "stall", 0x3A: "enabled", 0xF1: "status"}[c], []).append((tt, b[1]))
        elif c == 0x83 and len(b) == 4:
            out.setdefault("ma_readback", []).append((tt, int.from_bytes(b[1:3], "big")))
        elif c in (0x3D, 0x83, 0xF3, 0x9D) and len(b) == 3:
            out.setdefault(f"ack_{c:02X}", []).append((tt, b[1]))
    return out


def timeline(d):
    tv, v = rpm(d["t"], d["p"], 0.01)
    cmds = {lbl: t for t, h, lbl in d["cmds"] if ":" in lbl}
    st = states(d)
    res = {"cmds": cmds, "peak_rpm": float(np.abs(v).max()) if len(v) else 0.0,
           "total_rev": float((d["p"][-1] - d["p"][0]) / CPR) if len(d["p"]) else 0.0}
    for k, (a, b) in {"before_restore": ("rw:F6go", "rw:restore"), "after_restore": ("rw:restore", "rw:release"),
                      "after_release": ("rw:release", "rw:enable"), "after_enable": ("rw:enable", None)}.items():
        if a not in cmds and a.replace("F6", "F5") in cmds:
            a = a.replace("F6", "F5")
        if a not in cmds:
            continue
        t1, t2 = cmds[a], cmds.get(b, d["t"][-1]) if b else d["t"][-1]
        m = (tv >= t1) & (tv < t2)
        pm = (d["t"] >= t1) & (d["t"] < t2)
        res[k] = dict(peak_rpm=float(np.abs(v[m]).max()) if m.any() else 0.0,
                      rev=float(np.ptp(d["p"][pm]) / CPR) if pm.any() else 0.0,
                      **{n: sorted({x for t, x in st.get(n, []) if t1 <= t < t2}) for n in ("stall", "enabled", "status")},
                      err39_end=next((x for t, x in reversed(st.get("err39", [])) if t < t2), None))
    res["ma_readback"] = st.get("ma_readback", [])
    res["acks"] = {k: v for k, v in st.items() if k.startswith("ack_")}
    return res, (tv, v), st


def trips(d):
    """criterion 類 capture → [(rpm, W 單位, E 計數(手冊 28000=360°), trip_s)]；trip 取 0x3E 由 0→1 前後兩次讀取的中點。"""
    st = np.array(states(d).get("stall", []), float).reshape(-1, 2)
    out = []
    for t, _, lbl in d["cmds"]:
        if lbl.startswith("cr:") and lbl.endswith(":go"):
            _, r, w, deg, _ = lbl.split(":")
            after = st[st[:, 0] > t]
            i = int(np.argmax(after[:, 1] == 1))
            if after[i, 1] != 1:
                continue
            lo = after[i - 1, 0] if i > 0 else t
            out.append((int(r), int(w), round(float(deg) * 28000 / 360), (after[i, 0] + lo) / 2 - t))
    return out


SPEED_GAIN = 1.0037  # 實測轉速比指令快 0.37%（0x39 斜率亦同）


def fit_trip(rows):
    """t_trip = E / (K·r) + u·W + c 的線性最小平方：回傳 K(計數/圈)、u(s/視窗單位)、c(s)、殘差 RMS(s)。"""
    A = np.array([[e / (r / 60 * SPEED_GAIN), w, 1.0] for r, w, e, _ in rows])
    y = np.array([x[3] for x in rows])
    c, *_ = np.linalg.lstsq(A, y, rcond=None)
    res = y - A @ c
    return dict(K=1 / c[0], unit_s=c[1], offset_s=c[2], rms_s=float(np.sqrt((res ** 2).mean())))
