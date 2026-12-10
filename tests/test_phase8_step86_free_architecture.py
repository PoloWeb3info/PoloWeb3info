"""Step 8.6 — Free / Zero Paid Subscription Architecture."""

from ai_futures_pro import __version__
from ai_futures_pro.architecture.free_only import (
    ALLOWED_MARKET_COSTS,
    FREE_ONLY_POLICY,
    FREE_STACK,
    FreeOnlyArchitecture,
)


def test_version_at_least_085():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 8, 5]


def test_policy_has_ten_rules():
    assert len(FREE_ONLY_POLICY) == 10
    assert "No paid API subscription" in FREE_ONLY_POLICY["1"]
    assert "fake data" in FREE_ONLY_POLICY["9"].lower()


def test_free_stack_covers_core_services():
    assert "Binance Futures API" in FREE_STACK
    assert "Machine Learning" in FREE_STACK
    assert "Admin Dashboard" in FREE_STACK


def test_market_fees_allowed_not_subscriptions():
    assert "exchange_trading_fee" in ALLOWED_MARKET_COSTS
    assert "funding_fee" in ALLOWED_MARKET_COSTS


def test_snapshot_zero_paid():
    arch = FreeOnlyArchitecture()
    snap = arch.snapshot()
    assert snap["zero_paid_subscription"] is True
    assert snap["paid_api_required"] is False
    assert snap["paid_ai_required"] is False
    assert snap["coinglass"]["paid_plan_required"] is False
    assert snap["coinglass"]["parity_claim"] is False
    assert snap["import_audit"]["compliant"] is True


def test_gate_allows_clean_report():
    arch = FreeOnlyArchitecture()
    gate = arch.trade_gate(
        report={"last_close": 100.0, "decision": "LONG"},
        futures_intel={
            "status": "ok",
            "fill_missing_with_estimates": False,
            "collected": ["open_interest", "funding_rate", "price"],
            "funding": {"funding_rate": 0.0001, "mark_price": 100.0},
            "oi": {"open_interest": 1e6},
            "cancel_signal": False,
        },
    )
    assert gate["allowed"] is True


def test_gate_skips_on_cancel_signal():
    arch = FreeOnlyArchitecture()
    gate = arch.trade_gate(
        report={"signal_cancelled": True, "last_close": 100.0},
        futures_intel={"status": "cancel", "cancel_signal": True},
    )
    assert gate["allowed"] is False
    assert gate["error"] == "free_architecture_gate_blocked"
    assert "missing_critical_futures_data" in gate["reasons"]


def test_gate_forbids_fabricated_estimates():
    arch = FreeOnlyArchitecture()
    gate = arch.trade_gate(
        futures_intel={
            "status": "ok",
            "fill_missing_with_estimates": True,
            "funding": {"funding_rate": 0.0},
            "oi": {"open_interest": 1},
            "collected": ["funding_rate", "open_interest"],
        }
    )
    assert gate["allowed"] is False
    assert "fabricated_missing_data_forbidden" in gate["reasons"]


def test_gate_forbids_coinglass_paid_requirement():
    arch = FreeOnlyArchitecture()
    gate = arch.trade_gate(
        futures_intel={
            "status": "ok",
            "fill_missing_with_estimates": False,
            "funding": {"funding_rate": 0.0},
            "oi": {"open_interest": 1},
            "collected": ["funding_rate", "open_interest"],
            "coinglass": {"paid_plan_required": True},
        }
    )
    assert gate["allowed"] is False
    assert "coinglass_paid_plan_forbidden" in gate["reasons"]


def test_empty_detail_does_not_false_block():
    """paper_place may call gate before detail exists — empty must allow past this gate."""
    arch = FreeOnlyArchitecture()
    gate = arch.trade_gate(report=None, futures_intel=None)
    assert gate["allowed"] is True
