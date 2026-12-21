"""The Enable hold's codes and the hint each names: what a motion refusal shows for a held Enable (host/safety/
powerrules.py's verdicts and host/cal/zerogate.py's hold refusal read them from here)."""

# an Enable hold's code is its message's prefix: the whole-turn keeper's (host/safety/lastpose.py) or the calibration journal's
# (host/calrun/rezero.py, calwrites.py); a hold that names neither is the journal's, the stricter way out
HELD_HINTS = {
    "turn_doubt": "fix the whole turns first: cal vision-check writes them when its still finds them changed; while off or stopped, cal vision-apply writes them from the camera. `cal recalibrate` does both and goes home.",
    "rotation_alarm": "`cal dismiss` if the machine itself was turned or bumped (nothing moves, no zero is written); otherwise a crank slipped: `cal recalibrate`.",
    "cal_pending": "restart the server: its open reconciles the journal (host/calrun/rezero.py reconcile; still held: the log says why it could not)",
}


def held_code(held: str) -> str:
    code = held.split(":", 1)[0]
    return code if code in HELD_HINTS else "cal_pending"
