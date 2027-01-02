"""What a run records: one declaration per source, the only list of its fields (the tape header's `channels` and the MCAP file's topics and
schemas are both made from these; host/tapes/mcaptape.py; the classes are hwc.tape.fields'). No heavy import: the hub loads this."""

from __future__ import annotations

from hwc.tape.fields import T, Field, Source, tick_sources

SETPOINT = Field("setpoint", (6,), "mm, deg", "pose setpoint")
TICKS = tick_sources(6, "crank", SETPOINT, "plate")
ENCODER, COMMAND = TICKS.encoder, TICKS.command

CAMERA = Source(
    "camera",
    "frame",
    "camera frame: t_ready (host s it arrived), t_exp (the exposure: the simulated camera's true one; REAL's, arrival − τ, meta.camera.tau_s), px "
    "(the board's corners at their ChArUco ids, NaN: unseen or not printed; one row: the ball; null: none seen), pose (the plate pose it carries, mm and deg, the host's frame: "
    "REAL's the camera's own measurement through the judge, SIM's the twin's at the exposure; null: none), simulated (true: the simulated machine's, "
    "pixels from the virtual camera, host/served/simcam.py; false: a real camera's) (#423; add-only: a tape from before has no `pose` or `simulated`), "
    "and, where the detector said them, d_px (the ball's apparent diameter), conf, mode (acquire|track), det_ms (the detector's wall time on this frame) "
    "and camd's drop_q, drop_drv, drop_tap counters (#1012, #1008)",
    (
        Field("t_ready", unit="s", frame="host clock"),
        Field("t_exp", unit="s", frame="host clock"),
        Field("px", (-1, 2), "px"),
        Field("pose", (6,), "mm, deg"),
        Field("simulated", kind="boolean"),
        Field("d_px", unit="px"),
        Field("conf"),
        Field("mode", kind="string"),
        Field("drop_q", kind="integer"),
        Field("drop_drv", kind="integer"),
        Field("drop_tap", kind="integer"),
        Field("det_ms", unit="ms"),
    ),
)
HEALTH = Source(
    "health",
    "health",
    "one G474 HEALTH frame: t, core, leg",
    (T, Field("core", kind="object"), Field("leg", kind="object")),
)
SENT_LOG = Source(
    "command/sent",
    "sent",
    "one sent sample of the runner's log: t, q (rad)",
    (T, Field("q", (6,), "rad", "crank (sent)")),
)
EVENTS = Source(
    "events",
    "log",
    "one line of the session's event log (a mode, a move, a power change, a Stop…): t (link s), what (its kind), fields",
    (T, Field("what", kind="string"), Field("fields", kind="object")),
)
STREAM_IN = Source(
    "command/stream_in",
    "stream_in",
    "one stream target as it reached the host: t (link s), ask (the page's command count), target (mm, deg), omega (the bandwidth it set, rad/s; null: none)",
    (T, Field("ask", kind="integer"), Field("target", (6,), "mm, deg"), Field("omega", unit="rad/s")),
)
IMU = Source(
    "imu",
    "aux",
    "one ESP32-C3 line through the G474's AUX as the link filed it: t (link s, its arrival), seq (the G474's 16-bit count), text (raw: `imu ...` samples at the ranges in force: meta.imu_cfg as the run began (absent: no ESP link), then each later `ok imu ...` range answer; boots; not the heartbeat `ESP,...`). Read by host/tapes/imutape.py (one path for a SIM and a REAL tape)",
    (T, Field("seq", kind="integer"), Field("text", kind="string")),
)

EVENT_SOURCES = (CAMERA, HEALTH, SENT_LOG, EVENTS, STREAM_IN, IMU)
SOURCES = (ENCODER, COMMAND, *EVENT_SOURCES)
