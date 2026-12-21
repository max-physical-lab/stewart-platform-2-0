"""Camd's per-profile UVC exposure/gain selection: which manual values each camera profile runs with."""

from __future__ import annotations

import argparse


def profile_uvc(
    args: argparse.Namespace,
) -> tuple[dict[str, float | None], dict[str, float | None]]:
    """Per-profile (exposure_ms, gain) maps for board and ball, falling back to --exposure-ms / --gain."""
    exposures = {
        "board": args.board_exposure_ms if args.board_exposure_ms is not None else args.exposure_ms,
        "ball": args.ball_exposure_ms if args.ball_exposure_ms is not None else args.exposure_ms,
    }
    gains = {
        "board": args.board_gain if args.board_gain is not None else args.gain,
        "ball": args.ball_gain if args.ball_gain is not None else args.gain,
    }
    return exposures, gains
