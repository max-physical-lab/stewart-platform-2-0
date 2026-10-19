"""The host's tick rate, once (audit A57). Every default that means "the host's tick" imports this
(Host, Live, balance/loop, validate, mech, delivery), so changing it moves them all. It is not the F5
timer (host/fwsend.py TICK: 800 Hz, the firmware's), nor catching/stroke.LAG (measured at 800 Hz)."""

RATE = 800.0  # Hz, host ticks
