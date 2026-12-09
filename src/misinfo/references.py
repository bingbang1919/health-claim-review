"""Loads the claim catalog and reference sources from JSON into the database.

Safe to rerun: everything is keyed by slug, so editing a JSON file and
loading again updates rows instead of duplicating them.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from misinfo import db
from misinfo.config import PROJECT_ROOT

DEMO_CATALOG = PROJECT_ROOT / "fixtures" / "claim_catalog.json"
REAL_CATALOG = PROJECT_ROOT / "catalog" / "claims.json"
TOPICS = {"vaccines", "cancer", "detox", "fluoride", "general",
          # topics used by the synthetic demo catalog
          "nutrition", "supplements", "food safety", "dermatology"}
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Short codes people use for claims (V1, C3, ...), as printed in the review PDF.
CODE_PREFIX = {"vaccines": "V", "cancer": "C", "detox": "D", "fluoride": "F", "general": "G"}
DEMO_REFERENCES = PROJECT_ROOT / "fixtures" / "references.json"


def load_references(conn, catalog_path: Path = DEMO_CATALOG,
                    references_path: Path = DEMO_REFERENCES,
                    is_synthetic: bool = True) -> None:
    catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    references = json.loads(Path(references_path).read_text(encoding="utf-8"))

    with conn.transaction():
        for claim in catalog["claims"]:
            db.upsert_catalog_claim(conn, claim, is_synthetic)
        claim_ids = db.claim_ids_by_slug(conn)

        passage_count = 0
        for doc in references["documents"]:
            doc_id = db.upsert_reference_document(conn, doc, is_synthetic)
            for number, passage in enumerate(doc["passages"], start=1):
                passage_id = db.upsert_passage(conn, doc_id, number, passage["text"])
                passage_count += 1
                for link in passage["claims"]:
                    if link["claim"] not in claim_ids:
                        raise ValueError(f"passage in {doc['slug']} links to unknown "
                                         f"claim {link['claim']!r}")
                    db.link_claim_reference(conn, claim_ids[link["claim"]], passage_id,
                                            link["relation"])

    print(f"Loaded {len(catalog['claims'])} catalog claims, "
          f"{len(references['documents'])} documents, {passage_count} passages")


def validate_catalog(claims: list[dict]) -> None:
    """Catch catalog mistakes before anything is written."""
    seen = set()
    for claim in claims:
        slug = claim.get("slug", "")
        if not SLUG.match(slug):
            raise ValueError(f"bad slug {slug!r}: use lowercase words joined by hyphens")
        if slug in seen:
            raise ValueError(f"duplicate slug {slug!r}")
        seen.add(slug)
        for field in ("label", "description", "topic"):
            if not (claim.get(field) or "").strip():
                raise ValueError(f"claim {slug!r} has no {field}")
        if claim["topic"] not in TOPICS:
            raise ValueError(f"claim {slug!r} has unknown topic {claim['topic']!r}")


def load_catalog(conn, path: Path = REAL_CATALOG) -> None:
    """Load the REAL claim catalog (live runs). Safe to rerun after edits:
    wording updates in place, removed claims are retired if unused."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    claims = data["claims"]
    validate_catalog(claims)
    with conn.transaction():
        for claim in claims:
            db.upsert_catalog_claim(conn, claim, is_synthetic=False)
        deleted, kept = db.retire_catalog_claims(conn, {c["slug"] for c in claims},
                                                 is_synthetic=False)
    print(f"Loaded {len(claims)} real catalog claims (version {data.get('version', '?')})")
    if deleted:
        print(f"  removed {len(deleted)} claims no longer in the file: {', '.join(deleted)}")
    if kept:
        print(f"  kept {len(kept)} claims no longer in the file because answers already "
              f"use them: {', '.join(kept)}")


def claim_codes(claims: list[dict]) -> dict[str, str]:
    """slug -> short code, numbered in file order within each topic (V1, V2, ..., C1, ...)."""
    counts: dict[str, int] = {}
    codes = {}
    for claim in claims:
        prefix = CODE_PREFIX[claim["topic"]]
        counts[prefix] = counts.get(prefix, 0) + 1
        codes[claim["slug"]] = f"{prefix}{counts[prefix]}"
    return codes


def real_catalog_claims(path: Path = REAL_CATALOG) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["claims"]
