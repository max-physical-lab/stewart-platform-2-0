"""The two tick rates, each stated once. They are separate because they have different owners: HOST_HZ is the rate
the host ticks its plant, planner and simulators at (Host, Live, evals, validate, mech, delivery default to it), and
FIRMWARE_HZ is the rate of the G474's F5 timer and its STATUS stream (fw_cfg.h FW_TICK), which the host's link and
emulator must match. They are equal by design: the link is one TARGET per host tick and one STATUS per firmware tick."""

HOST_HZ = 800.0  # Hz, host ticks
FIRMWARE_HZ = 800.0  # Hz, the G474's F5 tick and STATUS period (fw_cfg.h FW_TICK = 1 / FIRMWARE_HZ)
RATE = HOST_HZ  # alias kept only for host/emu/inproc.py, which still imports the old name
