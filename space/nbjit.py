"""The space kernels' numba decorator (cached). Their cache's freshness is
source/jitcache.py: each kernel module calls fresh(__file__) before its first
kernel, keying its cache to every source it imports (inlined kernels too)."""

from __future__ import annotations

from numba import njit as _njit


def njit(**kw):
    """Compiled once, cached; float division as numpy (inf/nan, as JS), not raising; without
    the GIL (only these kernels: coal's queries hold it, so parallel walks take processes)."""
    return _njit(cache=True, error_model="numpy", nogil=True, **kw)
