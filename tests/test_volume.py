"""Tests for terms-file loading (no database or network needed)."""
import json
from datetime import date

import pytest

from misinfo.config import PROJECT_ROOT, ConfigError
from misinfo.platforms.demo import DemoPlatform
from misinfo.volume import load_terms_file


def write(tmp_path, data):
    path = tmp_path / "terms.json"
    path.write_text(json.dumps(data))
    return path


def test_candidate_files_load():
    live = load_terms_file(PROJECT_ROOT / "configs" / "candidate_terms.json")
    assert live.term_count == 11 and live.language == "en"
    demo = load_terms_file(PROJECT_ROOT / "configs" / "candidate_terms_demo.json")
    assert demo.platform == "demo"


def test_too_many_terms_rejected(tmp_path):
    data = {"platform": "demo", "start_date": "2026-10-01", "end_date": "2026-10-02",
            "topics": {"t": [f"#t{i}" for i in range(31)]}}
    with pytest.raises(ConfigError, match="between 1 and 30"):
        load_terms_file(write(tmp_path, data))


def test_reversed_dates_rejected(tmp_path):
    data = {"platform": "demo", "start_date": "2026-10-05", "end_date": "2026-10-01",
            "topics": {"t": ["#a"]}}
    with pytest.raises(ConfigError, match="start_date"):
        load_terms_file(write(tmp_path, data))


def test_demo_counts_exclude_reposts_and_cover_every_day():
    result = DemoPlatform().count_posts("#detox", date(2026, 10, 1), date(2026, 11, 30))
    assert len(result.daily) == 61                 # every day present, zeros included
    assert result.total == 4                       # the 4 #detox posts in range
    assert result.cost_usd == 0
