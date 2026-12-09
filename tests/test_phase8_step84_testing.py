"""Step 8.4 — Testing Center (all 8 suites, no live orders)."""

from ai_futures_pro import __version__
from ai_futures_pro.testing.center import TESTING_SUITES, TestingCenter


def test_version_at_least_083():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 8, 3]


def test_suites_complete():
    assert list(TESTING_SUITES) == [
        "unit_testing",
        "historical_backtesting",
        "walk_forward_testing",
        "stress_testing",
        "execution_testing",
        "recovery_testing",
        "paper_trading",
        "controlled_live_testing",
    ]


def test_run_all_suites_pass_without_live():
    center = TestingCenter(paper_mode=True, live_armed=False, controlled_live_allowed=False)
    report = center.run_all()
    assert report["ok"] is True
    assert report["passed"] == 8
    assert report["live_order_placed"] is False
    assert report["profitability_promised"] is False
    by_name = {r["suite"]: r for r in report["results"]}
    assert by_name["unit_testing"]["ok"] is True
    assert by_name["historical_backtesting"]["ok"] is True
    assert by_name["walk_forward_testing"]["train_bars"] > 0
    assert by_name["walk_forward_testing"]["test_bars"] > 0
    assert by_name["stress_testing"]["high_volatility"] is True
    assert "partial_fill" in by_name["execution_testing"]["covers"]
    assert "server_restart" in by_name["recovery_testing"]["covers"]
    assert by_name["paper_trading"]["paper_mode"] is True
    live = by_name["controlled_live_testing"]
    assert live["status"] == "blocked_pending_user_yes"
    assert live["live_order_placed"] is False


def test_controlled_live_still_blocks_when_flags_partial():
    center = TestingCenter(
        paper_mode=False, live_armed=True, controlled_live_allowed=False
    )
    live = center.run_controlled_live_testing()
    assert live["live_order_placed"] is False
    assert live["status"] == "blocked_pending_user_yes"


def test_single_suite_runner():
    center = TestingCenter(paper_mode=True)
    unit = center.run_suite("unit_testing")
    assert unit["ok"] is True
    assert unit["passed"] == unit["total"]
