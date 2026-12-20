"""camd's record modes and camera profiles: the one list the camd daemon checks (vision/camd.py), its usage text names
(vision/camd_http.py) and the hub's verb table pins as enums (host/contract/verbtable.py).

Plain data with no imports: the hub and the real machine's modules read it without loading OpenCV (hub-imports, real-imports).
"""

RECORD_MODES = ("plate", "lens", "video")
# the camera's frame rate per profile (camd: --cam-fps, --ball-fps)
PROFILES = {"board": dict(fps=30.0), "ball": dict(fps=120.0)}
PROFILE_NAMES = tuple(PROFILES)
CALIBRATION_PROFILE = "calibration"
CALIBRATION_EXPOSURE_MS = 20.0  # REAL stationary plate with ten stickers, full lamp, gain 160
