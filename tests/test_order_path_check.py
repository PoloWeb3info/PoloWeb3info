"""Order payloads stay on the exchange tick and step, and BTC stays above the $30 cap."""

from tools.order_path_check import filter_problems, on_step, payloads, sample_plan


def test_sample_payloads_match_the_bot_rounding():
    filters = {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 20, "multiplier_up": 1.05, "multiplier_down": 0.95}
    setup = sample_plan("ETHUSDT", 2000.0, filters)
    built = payloads(setup, 2000.0, filters)
    assert built["entry"]["type"] == "LIMIT"
    assert built["entry"]["timeInForce"] == "IOC"
    assert built["entry"]["newOrderRespType"] == "RESULT"
    assert built["stop"]["type"] == "STOP_MARKET"
    assert built["stop"]["workingType"] == "MARK_PRICE"
    assert built["target"]["type"] == "TAKE_PROFIT_MARKET"
    assert built["target"]["workingType"] == "CONTRACT_PRICE"
    assert built["stop"]["closePosition"] == "true"
    assert on_step(built["entry"]["quantity"], filters["step"])
    assert on_step(built["entry"]["price"], filters["tick"])
    assert on_step(built["stop"]["triggerPrice"], filters["tick"])
    assert on_step(built["target"]["triggerPrice"], filters["tick"])
    assert built["notional"] <= 30
    assert filter_problems(built, filters, 2000.0) == []


def test_btc_minimum_notional_skips_the_thirty_dollar_order():
    filters = {"step": "0.001", "tick": "0.10", "min_qty": 0.001, "min_notional": 50}
    setup = sample_plan("BTCUSDT", 50000.0, filters)
    built = payloads(setup, 50000.0, filters)
    assert built["qty"] == 0
    assert filter_problems(built, filters, 50000.0) == ["size skipped"]
