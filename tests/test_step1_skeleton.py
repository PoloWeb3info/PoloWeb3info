"""Step 1 acceptance: locked config, sizing math, arming flags."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.risk.sizing import plan_position_size
from futures_ai_bot.security.arming import assert_orders_allowed, evaluate_arming


@pytest.fixture(autouse=True)
def _clear_futures_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith(
            (
                "MARKET_",
                "TRADE_",
                "TRADING_",
                "MODE",
                "FUTURES_",
                "SIGNAL_",
                "MTF_",
                "RISK_",
                "MAX_",
                "PAPER_",
            )
        ) or key in {"MODE"}:
            monkeypatch.delenv(key, raising=False)


def test_defaults_are_futures_paper_cross_size_score() -> None:
    s = load_settings()
    assert s.market_type == "futures"
    assert s.trading_mode == "paper"
    assert s.margin_type == "CROSSED"
    assert s.allow_long is True
    assert s.allow_short is True
    assert s.margin_per_trade_usdt == 6.0
    assert s.default_leverage == 5
    assert s.max_leverage == 10
    assert s.notional_usdt() == 30.0
    assert s.min_signal_score >= 80.0
    assert s.universe_size == 200
    assert s.signal_strategy == "vbr"
    assert s.vbr_structure_timeframe == "1h"
    assert s.vbr_confirm_timeframe == "1h"
    assert s.vbr_require_htf is False
    assert s.vbr_require_choch is False
    assert s.max_simultaneous_positions == 3
    assert s.stop_loss_pct == 0.7
    assert s.take_profit_pct == 1.2
    assert s.futures_live_enabled is False
    assert s.live_armed() is False
    assert s.block_spot_orders is True
    assert s.allow_withdraw is False


def test_spot_market_type_rejected() -> None:
    with pytest.raises(ValueError, match="Futures-only|spot"):
        FuturesSettings(market_type="spot").validate()


def test_load_settings_rejects_spot_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "spot")
    with pytest.raises(ValueError, match="Futures-only|spot"):
        load_settings()


def test_score_floor_cannot_drop_below_80(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIGNAL_QUALIFIED_MIN", "70")
    s = load_settings()
    assert s.min_signal_score == 80.0


def test_leverage_hard_cap_10(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FUTURES_LEVERAGE", "20")
    monkeypatch.setenv("FUTURES_MAX_LEVERAGE", "25")
    s = load_settings()
    assert s.default_leverage == 10
    assert s.max_leverage == 10


def test_sizing_six_by_five() -> None:
    s = load_settings()
    plan = plan_position_size(s, min_notional=5.0)
    assert plan.ok is True
    assert plan.margin_usdt == 6.0
    assert plan.leverage == 5
    assert plan.notional_usdt == 30.0
    assert plan.margin_type == "CROSSED"
    assert plan.reason == "ok"


def test_sizing_rejects_below_exchange_floor() -> None:
    s = replace(
        load_settings(),
        margin_per_trade_usdt=0.1,
        default_leverage=10,
        max_position_notional_usdt=1.0,
    )
    # notional = min(0.1*10, 1.0) = 1.0 < 5 floor
    plan = plan_position_size(s, min_notional=5.0)
    assert plan.ok is False
    assert plan.reason.startswith("notional_below_exchange_floor")


def test_paper_orders_allowed_by_default(tmp_path: Path) -> None:
    s = load_settings()
    state = evaluate_arming(s, kill_switch_path=tmp_path / "KILLSWITCH")
    assert state.paper_orders_allowed is True
    assert state.live_orders_allowed is False
    assert_orders_allowed(s, live=False, kill_switch_path=tmp_path / "KILLSWITCH")


def test_live_blocked_without_arming_flags(tmp_path: Path) -> None:
    s = replace(
        load_settings(),
        trading_mode="live",
        futures_live_enabled=False,
        paper_limits_validated_for_live=False,
    )
    # validate() would reject this incomplete live config — arming still denies
    state = evaluate_arming(s, kill_switch_path=tmp_path / "KILLSWITCH")
    assert state.live_orders_allowed is False
    with pytest.raises(PermissionError, match="live futures orders blocked"):
        assert_orders_allowed(s, live=True, kill_switch_path=tmp_path / "KILLSWITCH")


def test_live_requires_full_arming(tmp_path: Path) -> None:
    s = replace(
        load_settings(),
        trading_mode="live",
        futures_live_enabled=True,
        paper_limits_validated_for_live=True,
    )
    s.validate()
    state = evaluate_arming(s, kill_switch_path=tmp_path / "KILLSWITCH")
    assert state.live_armed is True
    assert state.live_orders_allowed is True


def test_kill_switch_blocks_paper_and_live(tmp_path: Path) -> None:
    ks = tmp_path / "KILLSWITCH"
    ks.write_text("stop\n", encoding="utf-8")
    paper = load_settings()
    live = replace(
        paper,
        trading_mode="live",
        futures_live_enabled=True,
        paper_limits_validated_for_live=True,
    )
    assert evaluate_arming(paper, kill_switch_path=ks).paper_orders_allowed is False
    assert evaluate_arming(live, kill_switch_path=ks).live_orders_allowed is False


def test_live_validate_requires_flags() -> None:
    with pytest.raises(ValueError, match="FUTURES_LIVE_ENABLED|futures_live"):
        FuturesSettings(trading_mode="live", futures_live_enabled=False).validate()
    with pytest.raises(ValueError, match="PAPER_LIMITS_VALIDATED"):
        FuturesSettings(
            trading_mode="live",
            futures_live_enabled=True,
            paper_limits_validated_for_live=False,
        ).validate()


def test_isolated_or_cross_margin_allowed() -> None:
    FuturesSettings(margin_type="ISOLATED").validate()
    FuturesSettings(margin_type="CROSSED").validate()
    with pytest.raises(ValueError, match="CROSSED|ISOLATED"):
        FuturesSettings(margin_type="WEIRD").validate()


def test_honesty_note_present() -> None:
    s = load_settings()
    assert "No profitability promise" in s.honesty_note
    assert "expectancy" in s.honesty_note.lower()
