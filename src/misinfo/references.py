"""Loads the claim catalog and reference sources from JSON into the database.

Safe to rerun: everything is keyed by slug, so editing a JSON file and
loading again updates rows instead of duplicating them.
"""
from __future__ import annotations

import json
from pathlib import Path

from misinfo import db
from misinfo.config import PROJECT_ROOT

DEMO_CATALOG = PROJECT_ROOT / "fixtures" / "claim_catalog.json"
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
