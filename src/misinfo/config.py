"""Run settings and environment settings.

Two kinds of settings live here:

* RunConfig: what ONE run should do (search terms, dates, limits, budget).
  Loaded from a JSON file in configs/ and saved into runs.config, so every
  result in the database can be traced to the settings that produced it.

* Environment settings: secrets and connection strings, read from .env.
  These are never written to the database or committed to git.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Safety ceilings no config file may exceed, however it is edited.
# They protect the $100 project budget from a typo like max_accounts: 5000.
HARD_LIMITS = {
    "max_discovery_posts_per_term": 500,
    "max_accounts": 200,
    "max_posts_per_account": 200,
}
HARD_BUDGET_CAP_USD = Decimal("50")

# How posts are sampled from each selected account (see collection.py):
#   timeline: its most recent posts in the window, reposts included
#   topic:    its own posts in the window that mention a topic term
COLLECTION_MODES = ("timeline", "topic")


class ConfigError(ValueError):
    """Raised when a run configuration is invalid."""


@dataclass(frozen=True)
class RunConfig:
    mode: str                       # 'demo' (fixtures, no real money) or 'live'
    platform: str                   # 'demo' or 'x'
    search_terms: tuple[str, ...]   # hashtags like '#vaccines', or plain keywords
    start_date: date                # inclusive
    end_date: date                  # inclusive
    max_discovery_posts_per_term: int
    max_accounts: int
    max_posts_per_account: int
    budget_cap_usd: Decimal
    language: str | None = None     # e.g. 'en'; None = any language
    min_followers: int = 0          # accounts below this are discovered but never selected
    discovery_slices: int = 1       # split the date range into this many equal time slices
    collection_mode: str = "timeline"   # one of COLLECTION_MODES
    topic_keywords: tuple[str, ...] = ()  # topic mode: searched along with search_terms
    collection_slices: int = 1      # topic mode: time slices per account, like discovery_slices

    def __post_init__(self) -> None:
        # Validate everything up front, so a bad config fails BEFORE any
        # API call is made or any row is written.
        if self.mode not in ("demo", "live"):
            raise ConfigError(f"mode must be 'demo' or 'live', got {self.mode!r}")
        if self.mode == "demo" and self.platform != "demo":
            raise ConfigError("demo mode must use the 'demo' platform")
        if self.mode == "live" and self.platform == "demo":
            raise ConfigError("live mode cannot use the 'demo' platform")

        if not self.search_terms:
            raise ConfigError("search_terms must not be empty")
        if len(set(t.lower() for t in self.search_terms)) != len(self.search_terms):
            raise ConfigError("search_terms contains duplicates")
        if any(not t.strip() for t in self.search_terms):
            raise ConfigError("search_terms contains a blank term")

        if self.start_date > self.end_date:
            raise ConfigError("start_date must be on or before end_date")

        for field_name, ceiling in HARD_LIMITS.items():
            value = getattr(self, field_name)
            if not isinstance(value, int) or value < 1:
                raise ConfigError(f"{field_name} must be a positive whole number")
            if value > ceiling:
                raise ConfigError(f"{field_name}={value} exceeds the hard limit of {ceiling}")

        if self.budget_cap_usd < 0:
            raise ConfigError("budget_cap_usd cannot be negative")
        if self.budget_cap_usd > HARD_BUDGET_CAP_USD:
            raise ConfigError(f"budget_cap_usd exceeds the hard limit of ${HARD_BUDGET_CAP_USD}")

        if self.language is not None and not self.language.replace("-", "").isalpha():
            raise ConfigError(f"language should be a code like 'en', got {self.language!r}")

        if not isinstance(self.min_followers, int) or self.min_followers < 0:
            raise ConfigError("min_followers must be a whole number, 0 or more")

        days = (self.end_date - self.start_date).days + 1
        if not isinstance(self.discovery_slices, int) or self.discovery_slices < 1:
            raise ConfigError("discovery_slices must be a whole number, 1 or more")
        if self.discovery_slices > days:
            raise ConfigError(f"discovery_slices ({self.discovery_slices}) is more than "
                              f"the {days} days in the date range")
        if self.discovery_slices > self.max_discovery_posts_per_term:
            raise ConfigError("discovery_slices is larger than max_discovery_posts_per_term, "
                              "so some slices would get no posts")

        if self.collection_mode not in COLLECTION_MODES:
            raise ConfigError(f"collection_mode must be one of {COLLECTION_MODES}, "
                              f"got {self.collection_mode!r}")
        if any(not k.strip() for k in self.topic_keywords):
            raise ConfigError("topic_keywords contains a blank term")
        if self.topic_keywords and self.collection_mode != "topic":
            raise ConfigError("topic_keywords only applies when collection_mode is 'topic'")
        if not isinstance(self.collection_slices, int) or self.collection_slices < 1:
            raise ConfigError("collection_slices must be a whole number, 1 or more")
        if self.collection_slices > 1 and self.collection_mode != "topic":
            raise ConfigError("collection_slices only applies when collection_mode is 'topic'")
        if self.collection_slices > days:
            raise ConfigError(f"collection_slices ({self.collection_slices}) is more than "
                              f"the {days} days in the date range")
        if self.collection_slices > self.max_posts_per_account:
            raise ConfigError("collection_slices is larger than max_posts_per_account, "
                              "so some slices would get no posts")

    @property
    def topic_terms(self) -> list[str]:
        """What topic collection searches for: the search terms plus the
        extra keywords, without repeats, in order."""
        seen, terms = set(), []
        for term in (*self.search_terms, *self.topic_keywords):
            if term.lower() not in seen:
                seen.add(term.lower())
                terms.append(term)
        return terms

    @classmethod
    def from_dict(cls, data: dict) -> RunConfig:
        try:
            return cls(
                mode=data["mode"],
                platform=data["platform"],
                search_terms=tuple(t.strip() for t in data["search_terms"]),
                start_date=date.fromisoformat(data["start_date"]),
                end_date=date.fromisoformat(data["end_date"]),
                max_discovery_posts_per_term=data["max_discovery_posts_per_term"],
                max_accounts=data["max_accounts"],
                max_posts_per_account=data["max_posts_per_account"],
                # str() first: Decimal(0.1) is inexact, Decimal("0.1") is exact.
                budget_cap_usd=Decimal(str(data["budget_cap_usd"])),
                language=data.get("language"),
                # .get with a default: configs (and stored runs) from before
                # this setting existed still load, meaning "no minimum".
                min_followers=data.get("min_followers", 0),
                discovery_slices=data.get("discovery_slices", 1),
                collection_mode=data.get("collection_mode", "timeline"),
                topic_keywords=tuple(k.strip() for k in data.get("topic_keywords", ())),
                collection_slices=data.get("collection_slices", 1),
            )
        except KeyError as missing:
            raise ConfigError(f"config is missing the setting {missing}") from None

    @classmethod
    def from_file(cls, path: str | Path) -> RunConfig:
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))

    def to_dict(self) -> dict:
        """JSON-friendly form, stored in runs.config."""
        return {
            "mode": self.mode,
            "platform": self.platform,
            "search_terms": list(self.search_terms),
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "max_discovery_posts_per_term": self.max_discovery_posts_per_term,
            "max_accounts": self.max_accounts,
            "max_posts_per_account": self.max_posts_per_account,
            "budget_cap_usd": str(self.budget_cap_usd),
            "language": self.language,
            "min_followers": self.min_followers,
            "discovery_slices": self.discovery_slices,
            "collection_mode": self.collection_mode,
            "topic_keywords": list(self.topic_keywords),
            "collection_slices": self.collection_slices,
        }


def _env(name: str, hint: str) -> str:
    load_dotenv(PROJECT_ROOT / ".env")
    value = os.environ.get(name)
    if not value:
        raise ConfigError(f"{name} is not set. {hint}")
    return value


def database_url() -> str:
    """Read DATABASE_URL from the environment (or the .env file)."""
    return _env("DATABASE_URL", "Copy .env.example to .env first.")


def typesafe_api_key() -> str:
    """The TypeSafe API key for Jev. Never printed, logged, or stored in the database."""
    return _env("TYPESAFE_API_KEY", "Add your TypeSafe API key to .env as TYPESAFE_API_KEY.")


def x_bearer_token() -> str:
    """The X API bearer token. Never printed, logged, or stored in the database."""
    return _env("X_BEARER_TOKEN", "Add your X API bearer token to .env.")
