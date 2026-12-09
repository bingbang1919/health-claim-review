"""Tests for the findings web page (no database)."""
import json
import re
from datetime import datetime

from misinfo.webpage import embed_json, merge_entries, render_page, safe_url


def row(user="a", slug="v2", stance="endorses", text="Vaccines &amp; harm.", day=1, post=1,
        ps=0.9, ph=0.95, pm=0.85, review=None, url="https://x.com/a/status/1"):
    return {"username": user, "slug": slug, "stance": stance, "sentence": text,
            "posted_at": datetime(2026, 11, day), "post_id": post, "p_stance": ps,
            "p_health": ph, "p_claim": pm, "needs_review": review is not None,
            "review_reason": review, "url": url}


def test_repeats_merge_with_count_dates_and_mean_scores():
    entries = merge_entries([row(day=3, post=2, ps=0.8), row(day=1, post=1, ps=1.0),
                             row(stance="rebuts"), row(user="b")])
    merged = next(e for e in entries if e["a"] == "a" and e["s"] == "endorses")
    assert merged["t"] == "Vaccines & harm."                 # entities decoded for reading
    assert (merged["n"], merged["d1"], merged["d2"], merged["p"]) == (2, "2026-11-01", "2026-11-03", [1, 2])
    assert merged["ps"] == 0.9
    assert len(entries) == 3                                 # other stance and account stay apart


def test_review_reasons_are_collected_once():
    entries = merge_entries([row(review="claim match below 80% confidence"),
                             row(review="claim match below 80% confidence")])
    assert entries[0]["r"] == ["claim match below 80% confidence"]
    mixed = merge_entries([row(review="claim match below 80% confidence"), row()])
    assert mixed[0]["n"] == 2 and mixed[0]["rv"] == 1


def test_control_characters_are_removed():
    entries = merge_entries([row(text="Hi\x1b[31m there‮")])
    assert entries[0]["t"] == "Hi[31m there"


def test_only_x_post_links_are_kept():
    assert safe_url("https://x.com/someone/status/123") == "https://x.com/someone/status/123"
    assert safe_url("javascript:alert(1)") is None
    assert safe_url("https://evil.example/x.com/a/status/1") is None
    assert safe_url(None) is None


def test_embedded_json_cannot_close_the_script_and_round_trips():
    data = {"t": "</script><script>alert(1)</script> &  "}
    text = embed_json(data)
    assert "<" not in text and ">" not in text
    assert json.loads(text) == data


def test_page_contains_no_raw_post_html():
    data = {"run": {"id": 21}, "entries": [{"t": "<img src=x onerror=alert(1)>"}]}
    page = render_page(data)
    assert "<img src=x" not in page
    assert re.search(r"<title>Run 21 findings</title>", page)
