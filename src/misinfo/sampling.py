"""Stratified sampling over time.

Search APIs return the NEWEST posts first. Asking for 60 posts from a
30-day window can return 60 posts from the last few hours, so the sample
reflects "who posted yesterday," not "who posts about this topic."

Instead, the date range is split into equal slices (strata) and each
slice gets an equal share of the posts. A burst of activity on one day
can then only fill its own slice's share.

These are pure functions (no database, no network), so they are easy to
test and to reason about.
"""
from __future__ import annotations

from datetime import date, timedelta


def date_slices(start: date, end: date, count: int) -> list[tuple[date, date]]:
    """Split an inclusive date range into `count` back-to-back slices.

    Days are shared as evenly as possible; when they don't divide evenly,
    the earliest slices get one extra day. Example: 30 days into 4 slices
    gives 8, 8, 7, 7 days.
    """
    total_days = (end - start).days + 1
    if not 1 <= count <= total_days:
        raise ValueError(f"cannot split {total_days} days into {count} slices")

    base, extra = divmod(total_days, count)
    slices = []
    slice_start = start
    for i in range(count):
        length = base + (1 if i < extra else 0)
        slice_end = slice_start + timedelta(days=length - 1)
        slices.append((slice_start, slice_end))
        slice_start = slice_end + timedelta(days=1)
    return slices


def split_evenly(total: int, parts: int) -> list[int]:
    """Share `total` posts across `parts` slices: 60 over 4 -> [15, 15, 15, 15].

    Any remainder goes to the earliest slices: 10 over 4 -> [3, 3, 2, 2].
    Shares a slice doesn't use (because it had fewer posts) are NOT moved
    to other slices; that would let busy periods take over again.
    """
    base, extra = divmod(total, parts)
    return [base + (1 if i < extra else 0) for i in range(parts)]


def slice_index(day: date, slices: list[tuple[date, date]]) -> int | None:
    """Which slice a date falls in (0-based), or None if outside all of them."""
    for i, (slice_start, slice_end) in enumerate(slices):
        if slice_start <= day <= slice_end:
            return i
    return None
