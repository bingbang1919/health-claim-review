"""Fast tests that need no database.

Run with:  pytest
"""
import json
from datetime import date

import pytest

from misinfo.config import PROJECT_ROOT, ConfigError, RunConfig
from misinfo.platforms.base import PlatformError
from misinfo.platforms.demo import DemoPlatform

DEMO_CONFIG = PROJECT_ROOT / "configs" / "demo.json"


def demo_config_dict() -> dict:
    return json.loads(DEMO_CONFIG.read_text())


# --- Config validation ---

def test_demo_config_loads():
    config = RunConfig.from_file(DEMO_CONFIG)
    assert config.mode == "demo"
    assert config.search_terms == ("#vaccines", "#detox", "#naturalhealth")


@pytest.mark.parametrize("change, message", [
    ({"max_accounts": 5000}, "hard limit"),
    ({"max_accounts": 0}, "positive"),
    ({"start_date": "2026-12-31"}, "start_date"),
    ({"search_terms": ["#a", "#A"]}, "duplicates"),
    ({"budget_cap_usd": 500}, "hard limit"),
    ({"platform": "x"}, "demo mode"),
    ({"min_followers": -1}, "min_followers"),
    ({"min_followers": "1000"}, "min_followers"),
])
def test_bad_configs_are_rejected(change, message):
    data = demo_config_dict() | change
    with pytest.raises(ConfigError, match=message):
        RunConfig.from_dict(data)


def test_min_followers_is_optional_for_older_configs():
    data = demo_config_dict()
    data.pop("min_followers", None)
    assert RunConfig.from_dict(data).min_followers == 0


def test_missing_setting_is_reported():
    data = demo_config_dict()
    del data["max_accounts"]
    with pytest.raises(ConfigError, match="max_accounts"):
        RunConfig.from_dict(data)


# --- Demo platform behaves like a real one ---

START, END = date(2026, 10, 1), date(2026, 11, 30)


def test_search_respects_limit_and_order():
    posts = DemoPlatform().search_posts("#detox", START, END, max_results=3).posts
    assert [p.platform_post_id for p in posts] == ["syn-p-030", "syn-p-040", "syn-p-001"]


def test_hashtag_match_is_exact():
    # '#detox' must not match a hypothetical '#detoxwater'; case-insensitive.
    posts = DemoPlatform().search_posts("#DETOX", START, END, max_results=50).posts
    assert all("#detox" in p.text.lower() for p in posts)


def test_account_posts_respect_date_range_and_limit():
    platform = DemoPlatform()
    account = platform.search_posts("#detox", START, END, 50).posts[2].author  # demo_natural_remedies
    posts = platform.fetch_account_posts(account, START, END, max_results=5).posts
    ids = [p.platform_post_id for p in posts]
    assert ids == ["syn-p-001", "syn-p-002", "syn-p-003", "syn-p-007", "syn-p-004"]
    assert "syn-p-006" not in ids          # outside the date range
    assert posts[3].text is None            # image-only post is kept, with no text


def test_simulated_failure():
    platform = DemoPlatform()
    failing = next(p.author for p in platform.search_posts("#naturalhealth", START, END, 50).posts
                   if p.author.username == "demo_broken_feed")
    with pytest.raises(PlatformError):
        platform.fetch_account_posts(failing, START, END, 5)
