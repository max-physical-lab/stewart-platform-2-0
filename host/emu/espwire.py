"""The emulated ESP32-C3 on the G474's USART3, with its plate IMU (firmware/esp32c3-link: main.cpp, imu.cpp): the sim's plate IMU feeds the
same host code as the bench's (host/machine/espaux.py, host/calrun/imuwindow.py), through the firmware's own AUX tunnel (fw_aux.c, fw_app.c).

What it says, as the firmware does: `$ESP,<seq>,<up_ms>` at HEARTBEAT_HZ; an answer to each host line (`ping`, `imu`, `imu cfg a g d`,
`imu N`, `status`, else `? <line>`); and, at the asked rate, `imu ax ay az gx gy gz temp stamp` samples of the plate it rides on. A sample
is the specific force at the IMU's place on the plate (the plate's linear acceleration and the lever arm, in the sensor's axes:
host/sense/imumount.py sensor_axes, the bench's frame; the lever arm is the build's, host/sense/imumount.py lever) and its rate (the body rate
at the sample instant, from the attitudes at the last samples), with the MPU-6500's white noise. The gyro is REAL's: its bias and per-axis
sensitivity are the fit in design/imu/2026-12-21-gyro-residual/result.json (`gyro_fit`), the numbers the moving-gyro alarm takes out
(rtcore engine/gyro.rs). Not modelled: the accelerometer's scale (ideal; the bench's is measured, host/cal/imudyn.py) and its bias (`bias_g`,
hidden only by a test), the filters of both sensors, the sensor's delay (the sample is the plant's instant), and the mount's 0.44° that
REAL's fit found against the CAD (`axes` is the CAD's). The ESP's clock is the plant's."""

from __future__ import annotations

import json
import math

import numpy as np
from scipy.spatial.transform import Rotation

from core import paths
from host.sense import imumount as IM

GYRO_FIT = paths.ROOT / "design" / "imu" / "2026-12-21-gyro-residual" / "result.json"
HEARTBEAT_HZ = 50  # the ESP's `$ESP` lines (main.cpp)
RATE_MAX = 1000  # imu.cpp RATE_MAX
AVG_MAX = 16  # imu.cpp AVG_MAX
AVG_DEFAULT = 5  # imu.cpp AVG_DEFAULT
NOISE_G, NOISE_RAD = (
    0.002,
    math.radians(0.02),
)  # per sample, 1 σ: the 12-04 holds' at-rest spread (0.014 °/s gyro, ~2 mg accel)
TEMP_C = 30.0
EZ = np.array([0.0, 0.0, 1.0])
G0 = IM.G0  # m/s² per g


def gyro_fit() -> tuple[np.ndarray, np.ndarray]:
    """(bias rad/s, per-axis sensitivity) of REAL's plate gyro in the sensor's axes: the `fit` of GYRO_FIT, read at call time. The moving-gyro
    alarm subtracts this bias and divides by these gains (rtcore engine/gyro.rs), so a wire that sends them reads no residual at rest or in translation."""
    fit = json.loads(GYRO_FIT.read_text())["fit"]
    return np.radians(np.asarray(fit["bias_dps"], float)), np.asarray(fit["k"], float)


def nmea(body: str) -> bytes:
    """`$<body>*HH\\r\\n` (firmware/common/nmea_line.h)."""
    x = 0
    for c in body.encode():
        x ^= c
    return f"${body}*{x:02X}\r\n".encode()


def lines(buf: bytearray) -> list[str]:
    """The checksummed bodies complete in `buf` (taken from it); a bad line is dropped, as nmea_rx does."""
    out = []
    while (end := buf.find(b"\n")) >= 0:
        raw = bytes(buf[: end + 1]).strip()
        del buf[: end + 1]
        if (
            raw.startswith(b"$")
            and len(raw) >= 4
            and raw[-3:-2] == b"*"
            and nmea(raw[1:-3].decode("ascii", "replace")).strip() == raw
        ):
            out.append(raw[1:-3].decode())
    return out


class EspWire:
    """`board` (host/emu/board.py Board): its firmware's AUX bytes and the plant's plate. A wire of the emulator (next_event, pump)."""

    def __init__(
        self,
        board,
        seed: int = 0,
        axes: np.ndarray | None = None,
        lever: np.ndarray | None = None,
        bias_g: np.ndarray | None = None,
        bias_rad_s: np.ndarray | None = None,
        gyro_gain: np.ndarray | None = None,
    ):
        self.board, self.rng = board, np.random.default_rng(seed + 0xE5)
        self.axes = IM.sensor_axes() if axes is None else axes
        # a hidden accelerometer bias (tests: the identification of host/cal/imuid.py must recover it from the lines), in the sensor's axes
        self.bias_g = np.zeros(3) if bias_g is None else np.asarray(bias_g, float)
        # the gyro's bias and sensitivity are REAL's fit unless a test hides them (an ideal sensor: zeros and ones)
        fit_bias, fit_gain = gyro_fit()
        self.bias_w = fit_bias if bias_rad_s is None else np.asarray(bias_rad_s, float)
        self.gain_w = fit_gain if gyro_gain is None else np.asarray(gyro_gain, float)
        self.r = (
            IM.lever() if lever is None else np.asarray(lever, float)
        )  # mm: the IMU's place on the plate (the rig's imu section)
        self.spin = np.zeros(
            3
        )  # rad/s, world axes: the whole machine turned by hand (the emulator's `spin`), which no encoder sees
        self.cfg, self.rate, self.seq = IM.Range(), 0, 0
        self.avg, self.adlpf = AVG_DEFAULT, None  # imu avg <n>, imu cfg's accelerometer filter (None: not set)
        self.rx = bytearray()
        self.next_beat = self.next_sample = 0.0
        self.track: list[
            tuple[float, np.ndarray, Rotation]
        ] = []  # the IMU's place (mm) and the plate's attitude at the last four samples (t s), oldest first

    @property
    def t(self) -> float:
        return self.board.world.p.t

    def next_event(self) -> float:
        return min(self.next_beat, self.next_sample if self.rate else math.inf)

    def pump(self) -> None:
        app, t = self.board.app, self.t
        if not app.esp:  # (a rebooted firmware is a new AppC: the link is said again)
            app.set_esp(True)
        self.rx += app.aux_out()
        for body in lines(self.rx):
            if not body.startswith("G474,"):  # (the G474's own 1 Hz line: counted by the real ESP, not answered)
                self._say(app, t, self.answer(body))
        if t + 1e-12 >= self.next_beat:
            self._say(app, t, f"ESP,{self.seq},{int(t * 1000)}")
            self.seq += 1
            self.next_beat = t + 1 / HEARTBEAT_HZ
        if self.rate and t + 1e-12 >= self.next_sample:
            self._say(app, t, self.sample(t))
            self.next_sample = max(self.next_sample + 1 / self.rate, t)

    def _say(self, app, t: float, body: str) -> None:
        app.aux_rx(t, nmea(body))

    def answer(self, c: str) -> str:
        fixed = {
            "ping": lambda: f"pong {int(self.t * 1e6)}",
            "status": lambda: f"tx={self.seq} good=0 bad=0 g474=0",
            "imu": lambda: self.sample(self.t),
            "imu id": lambda: "imu id 0x72 mpu6500-family",  # (what the bench module answers: imu.cpp chip(), #481)
        }
        if c in fixed:
            return fixed[c]()
        if c.startswith("imu rate "):
            return self._rate_query(c)
        w = c.split()
        if w[:1] == ["imu"] and all(x.isdigit() for x in w[2 if w[1:2] in (["cfg"], ["avg"]) else 1 :]):
            if w[1:2] == ["cfg"] and len(w) in (5, 6):
                return self.cfg_line(*(int(x) for x in w[2:]))
            if w[1:2] == ["avg"] and len(w) == 3:
                return self._avg(int(w[2]))
            return self.rate_line(int(w[1])) if len(w) == 2 and w[1] != "avg" else f"? {c[:40]}"
        return f"? {c[:40]}"

    def _rate_query(self, command: str) -> str:
        query = command.removeprefix("imu rate ")
        if len(query) == 8 and all(digit in "0123456789abcdef" for digit in query):
            return f"ok imu rate={self.rate} query={query}"
        return f"? {command[:40]}"

    def cfg_line(self, a: int, g: int, f: int, af: int | None = None) -> str:
        if a > 3 or g > 3 or f > 6 or (af is not None and af > 7):
            return "? imu cfg <accel 0-3> <gyro 0-3> <dlpf 0-6> [<accel dlpf 0-7>]"
        self.cfg = IM.Range(a, g, f)
        if af is not None:
            self.adlpf = af  # (the emulated sensor is ideal: the accelerometer's filter has nothing to remove; the answer is the firmware's)
        return f"ok imu accel={2 << a}g gyro={250 << g}dps dlpf={f}" + (
            "" if self.adlpf is None else f" adlpf={self.adlpf}"
        )

    def _avg(self, n: int) -> str:
        """`imu avg <n>`: the firmware's oversample average (imu.cpp). The emulated sensor is ideal and a sample is the plant's instant, so the
        average changes nothing a host can see here (the stamp is the window's middle); the answers and the rate limit are the firmware's."""
        if not 1 <= n <= AVG_MAX or self.rate * n > RATE_MAX:
            return f"? imu avg <1-{AVG_MAX}> (rate x avg at most {RATE_MAX} reads/s)"
        self.avg = n
        return f"ok imu avg={n}"

    def rate_line(self, hz: int) -> str:
        self.rate, self.next_sample, self.track = min(hz, RATE_MAX // self.avg), self.t, []
        if hz == 0:
            self.avg = AVG_DEFAULT  # (imu.cpp imu_stop: the average is a stream's property)
        return f"ok imu rate={self.rate}"

    @staticmethod
    def _extrapolate(t: float, cs: list[tuple[float, np.ndarray]]) -> np.ndarray:
        """The value at t of the Lagrange polynomial through the centres `cs` (t_j, v_j), at most the last three (quadratic); none: zero."""
        cs = cs[-3:]
        out = np.zeros(3)
        for j, (tj, vj) in enumerate(cs):
            wj = 1.0
            for m, (tm, _) in enumerate(cs):
                if m != j:
                    wj *= (t - tm) / (tj - tm)
            out = out + wj * vj
        return out

    def _accel(self, t: float, p: np.ndarray) -> np.ndarray:
        """m/s² (world) at t, from the IMU's places p (mm) at t and at the last samples (`track`, oldest first, strictly before t). Three
        consecutive places (t₀, t₁, t₂) give the second difference 2 (v₁ − v₀) / (t₂ − t₀), v the first differences: the mean acceleration
        over the two spacings, centred on t₁. The newest such centre is one spacing before t, so the centres (up to three) are extrapolated
        to t by Lagrange's polynomial (quadratic: its error is O((ωΔ)³) in the motion's frequency ω and the spacing Δ). Fewer centres, a
        lower order; none: zero."""
        pts = [(x[0], x[1]) for x in self.track if x[0] < t] + [(t, p)]
        cs = []
        for (t0, p0), (t1, p1), (t2, p2) in zip(
            pts, pts[1:], pts[2:], strict=False
        ):  # (three consecutive samples per centre)
            v0, v1 = (p1 - p0) / (t1 - t0), (p2 - p1) / (t2 - t1)
            cs.append((t1, 2 * (v1 - v0) / (t2 - t0) * 1e-3))  # (mm → m)
        return self._extrapolate(t, cs)

    def _body_rate(self, t: float, R: Rotation) -> np.ndarray:
        """rad/s, the plate's body rate (plate axes) at t, from its attitude R at t and at the last samples (`track`, oldest first, strictly
        before t). Two consecutive attitudes give the rotation vector of their relative rotation over the spacing: the mean body rate,
        centred at the midpoint. The newest midpoint is half a spacing before t, so the midpoints (up to three) are extrapolated to t by
        Lagrange's polynomial (quadratic, as `_accel`: error O((ωΔ)³)). Fewer midpoints, a lower order (one: the mean rate over the last
        spacing, as a backward difference); none: zero."""
        pts = [(x[0], x[2]) for x in self.track if x[0] < t] + [(t, R)]
        cs = [
            ((t0 + t1) / 2, (r0.inv() * r1).as_rotvec() / (t1 - t0))
            for (t0, r0), (t1, r1) in zip(pts, pts[1:], strict=False)
        ]
        return self._extrapolate(t, cs)

    def sample(self, t: float) -> str:
        """One sample at plant time t. The specific force is the IMU's place's: f = axesᵀ Rᵀ (p̈/g0 + e_z), with p = the pose's translation
        + R·r the IMU's place in the world (mm) and p̈ from the plant's exact positions over the last samples (`_accel`): the second
        differences of three consecutive samples are averages over the two spacings, centred one spacing before t, and are extrapolated to
        t, so the result is the acceleration at t (not a lagged average: the ideal sensor has no delay). The gyro is the same: the rotation-vector
        differences of consecutive attitudes are mean rates centred at the midpoints, extrapolated to t (`_body_rate`), so the gyro and the
        accelerometer share one instant. A stream's first samples, and those after a rate change, have less history: the order drops, and
        with none p̈ and ω are 0."""
        pose = self.board.world.p.plant.pose()  # mm, deg from pose 0 (plant/plant.py)
        R = Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True)
        p = pose[:3] + R.apply(self.r)  # mm: the IMU's place in the world
        f = self.axes.T @ (R.inv().apply(self._accel(t, p) / G0 + EZ)) + self.bias_g + self.rng.normal(0, NOISE_G, 3)
        w = (
            self.gain_w * (self.axes.T @ (self._body_rate(t, R) + R.inv().apply(self.spin)))
            + self.bias_w
            + self.rng.normal(0, NOISE_RAD, 3)
        )  # (the body rate, plate axes -> the sensor's; then the sensor's gain and bias: the fit's model, design/imu/2026-12-21-gyro-residual/result.json)
        if not self.track or t > self.track[-1][0]:
            self.track = (self.track + [(t, p, R)])[-4:]
        a = np.clip(np.rint(f / self.cfg.g_per_count), -32768, 32767).astype(int)
        g = np.clip(np.rint(w / self.cfg.rad_per_count), -32768, 32767).astype(int)
        temp = round((TEMP_C - IM.TEMP_0) * IM.TEMP_LSB)
        return f"imu {a[0]} {a[1]} {a[2]} {g[0]} {g[1]} {g[2]} {temp} {int(t * 1e5) % 10_000_000:07d}"
