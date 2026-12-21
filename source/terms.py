"""The plant's numbers that a measurement's freshness depends on (host/machine/timing.py records them in delivery JSON; the judge in
assets/assetsfresh.py compares them). Pure constants, no imports: the judge reads them on the real hub, where no simulator may load."""

MACRO_DEFAULT = 5  # DT steps per MuJoCo step (plant/multirate.py): host/session/delivery.py measures on it
# multirate's rest and fine-step terms, by the names its telemetry and delivery JSON use (plant/multirate.py DEFAULTS, by index)
MULTIRATE_DEFAULTS = {
    "rest_v": 0.05,
    "rest_slip": 5e-3,
    "rest_wh": 0.34,
    "rest_t": 3e-3,
    "a_every": 4e-3,
    "fd_delta": 1e-3,
}
