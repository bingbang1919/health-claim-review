"""Tests for the run cost preview and the spend confirmation (no database)."""
from decimal import Decimal

from misinfo import cli
from misinfo.config import PROJECT_ROOT, RunConfig
from misinfo.estimate import estimate, print_preview
from misinfo.platforms.base import FETCH_ACCOUNT, SEARCH
from misinfo.platforms.x import XPlatform

from test_config_and_demo import demo_config_dict

X = XPlatform("unused-token")


def sliced_config(**changes) -> RunConfig:
    return RunConfig.from_dict(demo_config_dict() | {
        "max_discovery_posts_per_term": 20, "discovery_slices": 2,
        "max_accounts": 3, "max_posts_per_account": 10} | changes)


def test_new_run_counts_every_term_and_slice():
    config = sliced_config()
    est = estimate(config, X)
    assert est.searches == len(config.search_terms) * 2
    assert est.discovery_usd == est.searches * X.worst_case_cost(SEARCH, 10)
    assert est.accounts == 3 and not est.accounts_known
    assert est.collection_usd == 3 * X.worst_case_cost(FETCH_ACCOUNT, 10)
    assert est.total_usd == est.discovery_usd + est.collection_usd


def test_main_run_worst_case_is_known():
    """Guards the number quoted in the docs; update both if the config changes."""
    config = RunConfig.from_file(PROJECT_ROOT / "configs" / "main_run.json")
    est = estimate(config, X)
    assert (est.searches, est.discovery_usd, est.collection_usd) == (24, Decimal("8.64"), Decimal("3.40"))


def test_resume_skips_finished_slices_and_accounts():
    config = sliced_config()
    est = estimate(config, X, slice_done=lambda term, start, end: term == "#vaccines",
                   pending_collections=[10])
    assert est.searches == (len(config.search_terms) - 1) * 2
    assert est.accounts == 1 and est.accounts_known
    assert est.collection_usd == X.worst_case_cost(FETCH_ACCOUNT, 10)


def test_nothing_left_costs_nothing():
    est = estimate(sliced_config(), X, slice_done=lambda *a: True, pending_collections=[])
    assert est.total_usd == 0


def test_preview_is_limited_by_what_is_left_of_the_cap(capsys):
    est = estimate(sliced_config(), X)
    assert print_preview(est, Decimal("100"), Decimal("0"), live=True) == est.total_usd
    assert print_preview(est, Decimal("1.00"), Decimal("0.40"), live=True) == Decimal("0.60")
    assert print_preview(est, Decimal("1.00"), Decimal("1.20"), live=True) == 0
    assert "may stop early" in capsys.readouterr().out


def test_confirm_refuses_without_a_terminal(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.confirm_spend(Decimal("5"), assume_yes=False) is False
    assert cli.confirm_spend(Decimal("5"), assume_yes=True) is True
    assert cli.confirm_spend(Decimal("0"), assume_yes=False) is True   # free: no question


def test_confirm_asks_and_defaults_to_no(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    for answer, expected in [("y", True), ("YES", True), ("", False), ("n", False)]:
        monkeypatch.setattr("builtins.input", lambda prompt: answer)
        assert cli.confirm_spend(Decimal("5"), assume_yes=False) is expected
