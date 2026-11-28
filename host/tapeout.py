"""The channel maps of the tape (`sp2.tape/1`, docs/unify-plan/07 P4.3b): what each tick line's fields are, in the header's `channels`.
A writer names its channels once; a reader (Run.from_tape, P4.3d) and the tape's documentation read the same map. Data only."""

LEGS_CHANNELS = {"tick": [
    {"name": "theta_cmd", "shape": [6], "unit": "deg", "frame": "leg theta"},
    {"name": "theta_read", "shape": [6], "unit": "deg", "frame": "leg theta"},
    {"name": "c_deg", "shape": [6], "unit": "deg", "frame": "crank (sent)"},
    {"name": "r_deg", "shape": [6], "unit": "deg", "frame": "crank (read, raw encoder)"},
    {"name": "g474_t", "shape": [6], "unit": "s", "frame": "G474 clock"},
    {"name": "state", "shape": [], "unit": ""},
    {"name": "drives", "shape": [6], "unit": ""},
    {"name": "fault", "shape": [], "unit": ""},
    {"name": "phase", "shape": [], "unit": ""},
    {"name": "prog", "shape": [], "unit": "s"},
    {"name": "rate", "shape": [], "unit": ""},
]}
