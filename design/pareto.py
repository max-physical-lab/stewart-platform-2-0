"""The non-dominated rows (apart from design/select.py, which loads the collision stack, so design/extcam_layout.py does not)."""

def _dominates(b, a, keys) -> bool:
    return (all(b[k] * s >= a[k] * s for k, s in keys)
            and any(b[k] * s > a[k] * s for k, s in keys))


def pareto(rows: list, keys=(("J", 1), ("sMin", 1), ("dyn", 1))) -> list:
    return [a for a in rows if not any(b is not a and _dominates(b, a, keys) for b in rows)]
