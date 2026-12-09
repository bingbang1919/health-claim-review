"""Measure how many posts each candidate search term gets, before collecting.

Reads a terms file (see configs/candidate_terms.json), counts posts per
day for each term using the platform's cheap counting endpoint, stores
every result in term_volume_checks, and prints a comparison table.

Counting returns numbers only, never posts, so it is far cheaper than
searching: about $0.01 per term on X.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from misinfo import db
from misinfo.config import ConfigError
from misinfo.platforms import get_platform

MAX_TERMS = 30   # safety limit per check


@dataclass(frozen=True)
class TermsFile:
    platform: str
    language: str | None
    start_date: date
    end_date: date
    topics: dict[str, list[str]]     # topic name -> candidate terms

    @property
    def term_count(self) -> int:
        return sum(len(terms) for terms in self.topics.values())


def load_terms_file(path: str | Path) -> TermsFile:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    try:
        terms = TermsFile(
            platform=data["platform"],
            language=data.get("language"),
            start_date=date.fromisoformat(data["start_date"]),
            end_date=date.fromisoformat(data["end_date"]),
            topics={topic: [t.strip() for t in ts] for topic, ts in data["topics"].items()},
        )
    except KeyError as missing:
        raise ConfigError(f"terms file is missing {missing}") from None
    if terms.start_date > terms.end_date:
        raise ConfigError("start_date must be on or before end_date")
    if not 1 <= terms.term_count <= MAX_TERMS:
        raise ConfigError(f"a terms file must list between 1 and {MAX_TERMS} terms")
    return terms


def worst_case_cost(terms: TermsFile) -> Decimal:
    platform = get_platform(terms.platform, language=terms.language)
    return terms.term_count * platform.worst_case_count_cost(terms.start_date, terms.end_date)


def check_volumes(conn, terms: TermsFile) -> None:
    platform = get_platform(terms.platform, language=terms.language)
    days = (terms.end_date - terms.start_date).days + 1
    print(f"Counting posts {terms.start_date} to {terms.end_date} ({days} days)"
          + (f", language {terms.language}" if terms.language else "")
          + f", platform '{terms.platform}'")

    spent = Decimal("0")
    for topic, topic_terms in terms.topics.items():
        print(f"\n{topic}")
        print(f"  {'term':<22}{'posts':>10}{'per day':>10}   busiest day")
        for term in topic_terms:
            result = platform.count_posts(term, terms.start_date, terms.end_date)

            # Log the cost first: it was spent the moment the API answered.
            db.log_usage(conn, None, platform.service, "count_posts",
                         result.requests, result.cost_usd)
            db.insert_volume_check(conn, terms.platform, topic, term, result,
                                   terms.start_date, terms.end_date)
            spent += result.cost_usd

            per_day = result.total / days
            busiest = (max(result.daily.items(), key=lambda kv: kv[1])
                       if result.daily else None)
            busiest_text = f"{busiest[0]} ({busiest[1]:,})" if busiest and busiest[1] else "-"
            flag = "" if result.complete else "   (incomplete: page limit reached)"
            print(f"  {term:<22}{result.total:>10,}{per_day:>10.1f}   {busiest_text}{flag}")

    print(f"\nQueries exclude reposts{' and match language ' + terms.language if terms.language else ''}, "
          "so the counts match what discovery would search.")
    print(f"Cost of this check: ${spent:.3f}"
          + ("" if platform.service != "demo" else " (demo: free)"))
    real = db.total_real_spending(conn)
    print(f"Total real spending recorded across the project: ${real:.3f}")
