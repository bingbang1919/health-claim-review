"""Tests for stratified time slicing (pure functions, no database)."""
from datetime import date

import pytest

from misinfo.config import ConfigError, RunConfig
from misinfo.sampling import date_slices, slice_index, split_evenly

from test_config_and_demo import demo_config_dict


def test_thirty_days_into_four_slices():
    slices = date_slices(date(2026, 11, 8), date(2026, 12, 7), 4)
    lengths = [(end - start).days + 1 for start, end in slices]
    assert lengths == [8, 8, 7, 7]
    assert slices[0][0] == date(2026, 11, 8)
    assert slices[-1][1] == date(2026, 12, 7)


def test_slices_cover_every_day_exactly_once():
    start, end = date(2026, 1, 1), date(2026, 3, 31)
    slices = date_slices(start, end, 7)
    days = (end - start).days + 1
    covered = [slice_index(date.fromordinal(start.toordinal() + i), slices) for i in range(days)]
    assert None not in covered
    assert covered == sorted(covered)                  # in order, no gaps or overlaps
    assert len(set(covered)) == 7


def test_one_slice_is_the_whole_range():
    assert date_slices(date(2026, 1, 1), date(2026, 1, 31), 1) == [(date(2026, 1, 1), date(2026, 1, 31))]


def test_too_many_slices_rejected():
    with pytest.raises(ValueError):
        date_slices(date(2026, 1, 1), date(2026, 1, 3), 4)


@pytest.mark.parametrize("total, parts, expected", [
    (60, 4, [15, 15, 15, 15]),
    (10, 4, [3, 3, 2, 2]),
    (3, 3, [1, 1, 1]),
])
def test_split_evenly(total, parts, expected):
    assert split_evenly(total, parts) == expected
    assert sum(split_evenly(total, parts)) == total


def test_slice_index_outside_range():
    slices = date_slices(date(2026, 1, 1), date(2026, 1, 10), 2)
    assert slice_index(date(2025, 12, 31), slices) is None
    assert slice_index(date(2026, 1, 6), slices) == 1


@pytest.mark.parametrize("slices, message", [
    (0, "1 or more"),
    (100, "more than the"),         # demo range is 61 days
])
def test_config_rejects_bad_slice_counts(slices, message):
    with pytest.raises(ConfigError, match=message):
        RunConfig.from_dict(demo_config_dict() | {"discovery_slices": slices})


def test_config_rejects_more_slices_than_posts():
    data = demo_config_dict() | {"discovery_slices": 5, "max_discovery_posts_per_term": 3}
    with pytest.raises(ConfigError, match="no posts"):
        RunConfig.from_dict(data)
