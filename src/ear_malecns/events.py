"""Deterministic event controls on the simulator's integer time grid."""
from __future__ import annotations

import hashlib
import numpy as np


def event_digest(channels, times_s):
    channels = np.asarray(channels, dtype="<i8")
    times = np.asarray(times_s, dtype="<f8")
    return hashlib.sha256(channels.tobytes() + times.tobytes()).hexdigest()


def array_digest(values):
    return hashlib.sha256(np.asarray(values, dtype="<f8").tobytes()).hexdigest()


def as_bins(events, count, steps, dt):
    channels, times = (np.asarray(values) for values in events)
    if (channels.ndim != 1 or channels.dtype.kind not in "iu" or times.shape != channels.shape
            or not np.isfinite(times).all() or not count > 0 or not steps > 0 or not dt > 0):
        raise ValueError("Invalid channel event specification")
    floating = times / dt
    bins = np.rint(floating).astype(np.int64)
    if (not np.allclose(floating, bins, rtol=0, atol=1e-7) or np.any(bins < 0) or np.any(bins >= steps)
            or np.any(channels < 0) or np.any(channels >= count)
            or len(np.unique(channels * steps + bins)) != len(channels)):
        raise ValueError("Events must lie in unique in-range channel/time bins")
    return channels, bins


def _window(shape, locked):
    count, steps, dt = shape
    start, stop = locked
    if not 0 <= start < stop <= steps:
        raise ValueError("Event window must be an ordered pair of in-range bins")
    return count, steps, dt, start, stop


def _canonical(channels, bins, dt):
    order = np.lexsort((channels, bins))
    return channels[order], bins[order] * dt


def _inside(bins, start, stop):
    return (bins >= start) & (bins < stop)


def count_by_channel(events, shape, locked):
    count, steps, dt, start, stop = _window(shape, locked)
    c, b = as_bins(events, count, steps, dt)
    return np.bincount(c[_inside(b, start, stop)], minlength=count)


def match_counts(event_sets, reference, shape, locked, seed):
    """Thin across conditions to a channel-specific minimum. Share all outside-window events."""
    count, steps, dt, start, stop = _window(shape, locked)
    if not event_sets or reference not in event_sets:
        raise ValueError("Count matching needs a common outside-window reference")
    sets = {name: as_bins(event_sets[name], count, steps, dt) for name in sorted(event_sets)}
    counts = [np.bincount(c[_inside(b, start, stop)], minlength=count) for c, b in sets.values()]
    cap = np.min(counts, axis=0)
    ref_c, ref_b = sets[reference]
    outside = ~_inside(ref_b, start, stop)
    result = {}
    rng = np.random.default_rng(seed)
    for name, (c, b) in sets.items():
        active = _inside(b, start, stop)
        b_kept = [ref_b[outside]]
        c_kept = [ref_c[outside]]
        for channel, n in enumerate(cap):
            candidates = b[active & (c == channel)]
            picked = rng.choice(candidates, size=n, replace=False) if len(candidates) != n else candidates
            c_kept.append(np.full(n, channel, dtype=np.int64))
            b_kept.append(picked)
        result[name] = _canonical(np.concatenate(c_kept), np.concatenate(b_kept), dt)
    return result, cap


def uniform_times(events, shape, locked, seed):
    """Draw unique times per channel uniformly in the fixed window. Keep every outside event."""
    count, steps, dt, start, stop = _window(shape, locked)
    c, b = as_bins(events, count, steps, dt)
    null = b.copy()
    rng = np.random.default_rng(seed)
    inside = _inside(b, start, stop)
    for channel in range(count):
        mask = inside & (c == channel)
        null[mask] = rng.choice(stop - start, size=int(mask.sum()), replace=False) + start
    return _canonical(c, null, dt)
