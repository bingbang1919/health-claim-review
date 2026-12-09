"""Tests for topic-targeted collection (no database, no network)."""
import json
from datetime import date
from decimal import Decimal

import pytest

from misinfo.config import PROJECT_ROOT, ConfigError, RunConfig
from misinfo.estimate import estimate
from misinfo.platforms.base import SEARCH_ACCOUNT, PlatformAccount
from misinfo.platforms.demo import DemoPlatform
from misinfo.platforms.x import XPlatform, build_account_query

from test_config_and_demo import demo_config_dict
from test_x_platform import FakeResponse, make_platform, tweet

ACCOUNT = PlatformAccount("u1", "alice", "Alice", "https://x.com/alice", 5000, {})


def topic_config(**changes) -> RunConfig:
    return RunConfig.from_dict(demo_config_dict() | {
        "collection_mode": "topic", "topic_keywords": ["fluoride", "Vaccines", "seed oil"],
        "collection_slices": 2, "max_posts_per_account": 10} | changes)


# --- Config ---

def test_topic_terms_are_search_terms_plus_keywords_without_repeats():
    config = topic_config(search_terms=["#vaccines", "vaccines"])
    assert config.topic_terms == ["#vaccines", "vaccines", "fluoride", "seed oil"]


def test_old_configs_default_to_timeline():
    config = RunConfig.from_dict(demo_config_dict())
    assert (config.collection_mode, config.topic_keywords, config.collection_slices) == ("timeline", (), 1)


@pytest.mark.parametrize("changes, message", [
    ({"collection_mode": "random"}, "collection_mode must be"),
    ({"collection_mode": "timeline"}, "only applies when collection_mode is 'topic'"),
    ({"topic_keywords": [" "]}, "blank"),
    ({"collection_slices": 0}, "1 or more"),
    ({"collection_slices": 11}, "larger than max_posts_per_account"),
])
def test_bad_topic_settings_rejected(changes, message):
    with pytest.raises(ConfigError, match=message):
        topic_config(**changes)


# --- X query and request ---

def test_account_query_uses_id_grouping_and_excludes_reposts():
    query = build_account_query("12345", ["#vaccines", "fluoride", "seed oil"], "en")
    assert query == 'from:12345 (#vaccines OR fluoride OR "seed oil") -is:retweet lang:en'


def test_topic_run_config_fits_query_limit():
    config = RunConfig.from_file(PROJECT_ROOT / "configs" / "topic_run.json")
    # Longest possible X account ID is 19 digits.
    assert len(build_account_query("9" * 19, config.topic_terms, config.language)) <= 512


def test_account_search_asks_for_no_authors_and_bills_no_user_reads():
    platform, session, _ = make_platform(
        FakeResponse(body={"data": [tweet("1", text="fluoride is poison")]}), language="en")
    result = platform.search_account_posts(ACCOUNT, ["fluoride"], date(2026, 12, 5),
                                           date(2026, 12, 7), 8)
    params = session.calls[0]["params"]
    assert params["query"].startswith("from:u1 (fluoride)")
    assert "expansions" not in params
    assert params["max_results"] == 10               # X's minimum page size
    assert result.user_reads == 0 and result.post_reads == 1
    assert result.posts[0].author.username == "alice"


def test_worst_case_has_no_user_reads():
    x = XPlatform("unused")
    assert x.worst_case_cost(SEARCH_ACCOUNT, 8) == 10 * Decimal("0.005")


# --- Demo platform ---

def test_demo_account_search_matches_terms_and_skips_reposts():
    demo = DemoPlatform()
    natural = PlatformAccount("syn-a-001", "demo_natural_remedies", None, "", 1, {})
    result = demo.search_account_posts(natural, ["detox", "raw milk"],
                                       date(2026, 10, 1), date(2026, 11, 30), 10)
    texts = [p.text for p in result.posts]
    assert any("detox" in t.lower() for t in texts)
    assert not any(p.post_type == "repost" for p in result.posts)    # raw milk post is a repost


# --- Cost estimate ---

def test_topic_estimate_counts_every_slice_per_account():
    config = topic_config(max_accounts=3)
    x = XPlatform("unused")
    est = estimate(config, x, slice_done=lambda *a: True)
    # 10 posts over 2 slices = 5 + 5; each call is at least one 10-post page.
    assert est.collection_usd == 3 * 2 * x.worst_case_cost(SEARCH_ACCOUNT, 5)
    assert est.discovery_usd == 0
