"""Values for a JSON document: one owner of "a NaN is null" for every tape writer (the recording's, the run writer's MCAP stream) and the
hub's documents. A leaf: the MCAP writer uses it without loading the tape module (which reads it back: no import cycle)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def json_safe(x: Any) -> Any:
    """`x` for a JSON document: numpy values as Python ones, a NaN or inf number as null, through dicts and lists. A value that is not a
    number, string, bool, None, dict or list is left as it is (json then refuses it: nothing is dropped)."""
    if isinstance(x, np.generic):
        x = x.item()
    if isinstance(x, np.ndarray):
        return json_safe(x.tolist())
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: json_safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [json_safe(v) for v in x]
    return x
