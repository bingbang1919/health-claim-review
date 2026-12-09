"""Tests for the claim catalog files (no database)."""
import json

import pytest

from misinfo.references import DEMO_CATALOG, REAL_CATALOG, validate_catalog


def claims(path):
    return json.loads(path.read_text())["claims"]


def test_real_catalog_is_valid_and_fits_jev():
    real = claims(REAL_CATALOG)
    validate_catalog(real)
    assert 10 <= len(real) <= 240          # Jev is reliable up to about 240 options


def test_real_and_demo_slugs_never_overlap():
    assert not {c["slug"] for c in claims(REAL_CATALOG)} & {c["slug"] for c in claims(DEMO_CATALOG)}


def test_descriptions_describe_claims_without_judging_them():
    for claim in claims(REAL_CATALOG):
        assert claim["description"].startswith("Claims that")
        assert not any(word in claim["description"].lower()
                       for word in ("false", "myth", "debunked", "misinformation"))


@pytest.mark.parametrize("bad, message", [
    ({"slug": "Bad Slug"}, "bad slug"),
    ({"label": ""}, "no label"),
    ({"topic": "astrology"}, "unknown topic"),
])
def test_bad_claims_rejected(bad, message):
    claim = {"slug": "ok-claim", "label": "L", "topic": "vaccines", "description": "Claims that x."}
    with pytest.raises(ValueError, match=message):
        validate_catalog([claim | bad])


def test_duplicate_slugs_rejected():
    claim = {"slug": "ok-claim", "label": "L", "topic": "vaccines", "description": "Claims that x."}
    with pytest.raises(ValueError, match="duplicate"):
        validate_catalog([claim, claim])
