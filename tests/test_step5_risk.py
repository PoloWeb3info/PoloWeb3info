"""Step 5 acceptance: Cross risk gates, caps, pauses, kill switch."""

from __future__ import annotations

from pathlib import Path

from futures_ai_bot.config.settings import FuturesSettings
from futures_ai_bot.risk import (
    AccountRiskState,
    apply_loss_streak,
    evaluate_entry_risk,
    plan_position_size,
)


def test_default_entry_risk_ok() -> None:
    settings = FuturesSettings()
    state = AccountRiskState(wallet_balance_usdt=100, available_balance_usdt=100, equity_usdt=100)
    res = evaluate_entry_risk(settings=settings, state=state, mark_price=50_000.0)
    assert res.ok is True
    assert res.reason == "risk_ok"
    assert res.sizing["margin_usdt"] == 6.0
    assert res.sizing["leverage"] == 5
    assert res.sizing["notional_usdt"] == 30.0
    assert res.sizing["quantity"] == 30.0 / 50_000.0
    assert settings.max_simultaneous_positions == 3


def test_cannot_exceed_leverage_or_notional_caps() -> None:
    settings = FuturesSettings()
    plan = plan_position_size(settings)
    assert plan.leverage <= settings.max_leverage
    assert plan.notional_usdt <= settings.max_position_notional_usdt


def test_max_positions_blocks() -> None:
    settings = FuturesSettings(max_simultaneous_positions=2)
    state = AccountRiskState(open_positions=2, available_balance_usdt=100, wallet_balance_usdt=100)
    res = evaluate_entry_risk(settings=settings, state=state)
    assert res.ok is False
    assert res.reason == "max_positions"


def test_daily_and_drawdown_pauses() -> None:
    settings = FuturesSettings(max_daily_loss_pct=1.0, max_drawdown_pct=5.0)
    daily = AccountRiskState(
        wallet_balance_usdt=100,
        available_balance_usdt=100,
        equity_usdt=100,
        peak_equity_usdt=100,
        daily_realized_pnl_usdt=-1.5,
    )
    assert daily.daily_loss_pct() >= 1.0
    res = evaluate_entry_risk(settings=settings, state=daily)
    assert res.ok is False
    assert res.reason == "daily_loss_pause"

    dd = AccountRiskState(
        wallet_balance_usdt=100,
        available_balance_usdt=90,
        equity_usdt=90,
        peak_equity_usdt=100,
    )
    assert dd.drawdown_pct() >= 5.0
    res2 = evaluate_entry_risk(settings=settings, state=dd)
    assert res2.ok is False
    assert res2.reason == "max_drawdown_pause"


def test_consecutive_loss_cooldown() -> None:
    settings = FuturesSettings(max_consecutive_losses=3)
    state = AccountRiskState(available_balance_usdt=100, wallet_balance_usdt=100)
    apply_loss_streak(state, settings=settings, lost=True, now_ts=1_000.0, cooldown_sec=60)
    apply_loss_streak(state, settings=settings, lost=True, now_ts=1_001.0, cooldown_sec=60)
    apply_loss_streak(state, settings=settings, lost=True, now_ts=1_002.0, cooldown_sec=60)
    assert state.consecutive_losses == 3
    assert state.cooldown_until_ts == 1_062.0
    res = evaluate_entry_risk(settings=settings, state=state, now_ts=1_010.0)
    assert res.ok is False
    assert res.reason == "consecutive_loss_cooldown"


def test_kill_switch_blocks(tmp_path: Path) -> None:
    ks = tmp_path / "KILLSWITCH"
    ks.write_text("stop\n", encoding="utf-8")
    res = evaluate_entry_risk(
        settings=FuturesSettings(),
        state=AccountRiskState(available_balance_usdt=100, wallet_balance_usdt=100),
        kill_switch_path=ks,
    )
    assert res.ok is False
    assert res.reason in {"kill_switch_engaged", "paper_blocked"}


def test_insufficient_margin_and_cross_overcommit() -> None:
    settings = FuturesSettings()
    poor = AccountRiskState(wallet_balance_usdt=100, available_balance_usdt=1.0, equity_usdt=100)
    res = evaluate_entry_risk(settings=settings, state=poor)
    assert res.ok is False
    assert res.reason == "insufficient_margin"

    # available covers one margin ($6) but open margin already near wallet → overcommit
    over = AccountRiskState(
        wallet_balance_usdt=10.0,
        available_balance_usdt=6.0,
        equity_usdt=10.0,
        peak_equity_usdt=10.0,
        open_margin_usdt=6.0,
    )
    res2 = evaluate_entry_risk(settings=settings, state=over)
    assert res2.ok is False
    assert res2.reason == "cross_margin_overcommit"


def test_liquidation_buffer() -> None:
    settings = FuturesSettings()
    state = AccountRiskState(
        wallet_balance_usdt=100,
        available_balance_usdt=100,
        equity_usdt=100,
        min_liq_distance_frac=0.02,
    )
    res = evaluate_entry_risk(settings=settings, state=state, min_liq_distance_frac=0.05)
    assert res.ok is False
    assert res.reason == "liquidation_buffer"


def test_weekly_loss_pause() -> None:
    settings = FuturesSettings(max_weekly_loss_pct=2.5)
    state = AccountRiskState(
        wallet_balance_usdt=100,
        available_balance_usdt=100,
        equity_usdt=100,
        peak_equity_usdt=100,
        weekly_realized_pnl_usdt=-3.0,
    )
    res = evaluate_entry_risk(settings=settings, state=state)
    assert res.ok is False
    assert res.reason == "weekly_loss_pause"
