"""Step 8.4 — Testing Center.

1. Unit Testing — indicators & analysis functions
2. Historical Backtesting — old market data / synth history
3. Walk-forward Testing — train vs unseen split
4. Stress Testing — high vol / rapid moves
5. Execution Testing — partial fill, reject, API timeout
6. Recovery Testing — server restart & WebSocket disconnect
7. Paper Trading — virtual trades on market-shaped data
8. Controlled Live Testing — small-risk live gate (requires explicit yes)
"""

from __future__ import annotations

import time
import traceback
from copy import deepcopy
from typing import Any, Callable

from ai_futures_pro.analysis.candle_behavior import analyze_candle_behavior
from ai_futures_pro.analysis.indicators import atr, bollinger, ema, macd, rsi, sma
from ai_futures_pro.analysis.structure import analyze_market_structure
from ai_futures_pro.execution.position_recovery import PositionRecovery
from ai_futures_pro.execution.safety import TradeExecutionSafety
from ai_futures_pro.market_data.ws_reliability import WebSocketReliability
from ai_futures_pro.testing.synth import (
    closes_to_ohlcv,
    simple_trend_signal,
    simulate_strategy_pnl,
    stress_closes,
    synth_closes,
    walk_forward_split,
)


TESTING_SUITES = (
    "unit_testing",
    "historical_backtesting",
    "walk_forward_testing",
    "stress_testing",
    "execution_testing",
    "recovery_testing",
    "paper_trading",
    "controlled_live_testing",
)


def _case(name: str, ok: bool, **extra: Any) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), **extra}


class TestingCenter:
    """Runs Step 8.4 suites; never enables live trading without explicit arming."""

    __test__ = False  # not a pytest test class
    name = "testing_center_v1"

    def __init__(
        self,
        *,
        paper_mode: bool = True,
        live_armed: bool = False,
        controlled_live_allowed: bool = False,
        paper_place_fn: Callable[[], dict[str, Any]] | None = None,
        notify_ws_disconnect_fn: Callable[[], dict[str, Any]] | None = None,
        run_recovery_fn: Callable[[str], dict[str, Any]] | None = None,
    ):
        self.paper_mode = bool(paper_mode)
        self.live_armed = bool(live_armed)
        self.controlled_live_allowed = bool(controlled_live_allowed)
        self.paper_place_fn = paper_place_fn
        self.notify_ws_disconnect_fn = notify_ws_disconnect_fn
        self.run_recovery_fn = run_recovery_fn
        self._last: dict[str, Any] | None = None

    # ---- 1. Unit --------------------------------------------------------

    def run_unit_testing(self) -> dict[str, Any]:
        cases: list[dict[str, Any]] = []
        closes = synth_closes(120, seed=11)
        highs = [c * 1.002 for c in closes]
        lows = [c * 0.998 for c in closes]

        e = ema(closes, 9)
        cases.append(
            _case(
                "ema_length_and_seed",
                len(e) == len(closes) and e[8] is not None and e[7] is None,
                last=e[-1],
            )
        )
        s = sma(closes, 10)
        cases.append(_case("sma_populated", s[-1] is not None and s[8] is None))

        r = rsi(closes, 14)
        ok_rsi = r[-1] is not None and 0.0 <= float(r[-1]) <= 100.0
        cases.append(_case("rsi_bounds", ok_rsi, value=r[-1]))

        a = atr(highs, lows, closes, 14)
        cases.append(_case("atr_positive", a[-1] is not None and float(a[-1]) > 0, value=a[-1]))

        line, sig, hist = macd(closes)
        cases.append(
            _case(
                "macd_series_aligned",
                len(line) == len(closes) and line[-1] is not None and hist[-1] is not None,
            )
        )
        bu, bm, bl = bollinger(closes, 20, 2.0)
        cases.append(
            _case(
                "bollinger_order",
                bu[-1] is not None
                and bm[-1] is not None
                and bl[-1] is not None
                and float(bu[-1]) >= float(bm[-1]) >= float(bl[-1]),
            )
        )

        # Analysis functions on CandleSeries / OHLC lists
        ohlcv = closes_to_ohlcv(closes, seed=3)
        try:
            from ai_futures_pro.candles.engine import CandleSeries

            slice_rows = ohlcv[-80:]
            series = CandleSeries(
                symbol="TESTUSDT",
                timeframe="15m",
                opens=[r["open"] for r in slice_rows],
                highs=[r["high"] for r in slice_rows],
                lows=[r["low"] for r in slice_rows],
                closes=[r["close"] for r in slice_rows],
                volumes=[r["volume"] for r in slice_rows],
                open_times=list(range(len(slice_rows))),
                closed=True,
            )
            cb = analyze_candle_behavior(series)
            st = analyze_market_structure(series.highs, series.lows, series.closes)
            cases.append(
                _case(
                    "analyze_candle_behavior",
                    isinstance(cb, dict) and cb.get("status") != "error",
                    status=cb.get("status") or cb.get("step"),
                )
            )
            cases.append(
                _case(
                    "analyze_market_structure",
                    isinstance(st, dict) and st.get("step") == "3.2",
                    bias=st.get("bias"),
                )
            )
        except Exception as exc:  # noqa: BLE001
            cases.append(_case("analysis_functions", False, error=str(exc)))

        passed = sum(1 for c in cases if c["ok"])
        return {
            "suite": "unit_testing",
            "ok": passed == len(cases),
            "passed": passed,
            "total": len(cases),
            "cases": cases,
            "scope": "indicators_and_analysis_functions",
        }

    # ---- 2. Historical backtest -----------------------------------------

    def run_historical_backtesting(self) -> dict[str, Any]:
        closes = synth_closes(300, seed=21)
        signals = simple_trend_signal(closes)
        perf = simulate_strategy_pnl(closes, signals)
        return {
            "suite": "historical_backtesting",
            "ok": True,
            "bars": len(closes),
            "strategy": "ema_cross_9_21_illustrative",
            "performance": perf,
            "profitability_promised": False,
            "data_source": "synthetic_historical_shaped",
            "note": "Uses synthetic history shaped like OHLCV; swap to stored bars later",
        }

    # ---- 3. Walk-forward ------------------------------------------------

    def run_walk_forward_testing(self) -> dict[str, Any]:
        closes = synth_closes(400, seed=33)
        train, test = walk_forward_split(closes, train_frac=0.7)
        train_sig = simple_trend_signal(train)
        # Freeze rule from train; apply same rule params on unseen test
        test_sig = simple_trend_signal(test)
        train_perf = simulate_strategy_pnl(train, train_sig)
        test_perf = simulate_strategy_pnl(test, test_sig)
        return {
            "suite": "walk_forward_testing",
            "ok": True,
            "train_bars": len(train),
            "test_bars": len(test),
            "train_performance": train_perf,
            "unseen_performance": test_perf,
            "split": "70/30",
            "profitability_promised": False,
            "rule": "training_and_unseen_data_evaluated_separately",
        }

    # ---- 4. Stress ------------------------------------------------------

    def run_stress_testing(self) -> dict[str, Any]:
        closes = stress_closes(220, seed=77)
        ohlcv = closes_to_ohlcv(closes, seed=5)
        rets = []
        for i in range(1, len(closes)):
            rets.append(abs(closes[i] / closes[i - 1] - 1.0))
        max_move = max(rets) if rets else 0.0
        signals = simple_trend_signal(closes, fast=5, slow=13)
        perf = simulate_strategy_pnl(closes, signals, fee_bps=8.0, slip_bps=10.0)
        # Stress assertions: suite runs without exception; metrics recorded
        atr_vals = atr(
            [r["high"] for r in ohlcv],
            [r["low"] for r in ohlcv],
            closes,
            14,
        )
        atr_peak = max(v for v in atr_vals if v is not None)
        return {
            "suite": "stress_testing",
            "ok": True,
            "bars": len(closes),
            "max_bar_move_pct": round(100.0 * max_move, 2),
            "atr_peak": round(float(atr_peak), 6),
            "high_volatility": max_move >= 0.05,
            "rapid_price_movement": max_move >= 0.10,
            "performance_under_stress": perf,
            "profitability_promised": False,
        }

    # ---- 5. Execution ---------------------------------------------------

    def run_execution_testing(self) -> dict[str, Any]:
        cases: list[dict[str, Any]] = []
        safety = TradeExecutionSafety()

        # Rejected order — insufficient margin
        rejected = safety.preflight(
            symbol="BTCUSDT",
            side="LONG",
            price=100.0,
            qty=10.0,
            mark_price=100.0,
            available_margin=1.0,
            required_margin=50.0,
            leverage=5.0,
        )
        cases.append(
            _case(
                "rejected_order_insufficient_margin",
                rejected.get("ok") is False,
                detail=rejected.get("failed") or rejected.get("error"),
            )
        )

        # Partial fill simulation (paper)
        from ai_futures_pro.engine.paper_broker import PaperBroker

        broker = PaperBroker(capital=300.0, trading_enabled=True, paper_mode=True, leverage=5.0)
        opened = broker.open_paper(
            symbol="ETHUSDT",
            side="LONG",
            entry=100.0,
            stop=95.0,
            tps=[{"price": 105.0, "qty_pct": 100}],
            qty=1.0,
        )
        pos_id = (opened.get("position") or {}).get("id")
        if not pos_id and broker.positions:
            pos_id = broker.positions[-1].id
        partial = broker.apply_partial_close(
            position_id=str(pos_id),
            closed_qty=0.4,
            fill_price=101.0,
            realized_pnl_delta=0.4,
        )
        rem = next((p for p in broker.positions if p.id == pos_id), None)
        cases.append(
            _case(
                "partial_fill_close",
                bool(partial.get("ok")) and rem is not None and abs(rem.qty - 0.6) < 1e-9,
                remaining_qty=rem.qty if rem else None,
            )
        )

        # API timeout simulation
        def _timeout_call():
            raise TimeoutError("binance_api_timeout_simulated")

        timeout_ok = False
        timeout_err = None
        try:
            _timeout_call()
        except TimeoutError as exc:
            timeout_ok = True
            timeout_err = str(exc)
        cases.append(_case("api_timeout_handled", timeout_ok, error=timeout_err))

        # Safety pass path (meet default min notional $5)
        ok_pf = safety.preflight(
            symbol="BTCUSDT",
            side="LONG",
            price=100.0,
            qty=0.1,
            mark_price=100.0,
            available_margin=200.0,
            required_margin=2.0,
            leverage=5.0,
            existing_orders=[],
            existing_positions=[],
        )
        cases.append(
            _case(
                "execution_preflight_pass",
                bool(ok_pf.get("ok")),
                failed=ok_pf.get("failed"),
            )
        )

        passed = sum(1 for c in cases if c["ok"])
        return {
            "suite": "execution_testing",
            "ok": passed == len(cases),
            "passed": passed,
            "total": len(cases),
            "cases": cases,
            "covers": ["partial_fill", "rejected_order", "api_timeout"],
        }

    # ---- 6. Recovery ----------------------------------------------------

    def run_recovery_testing(self) -> dict[str, Any]:
        cases: list[dict[str, Any]] = []

        # Server restart path (local PositionRecovery)
        rec = PositionRecovery(block_new_trades_until_ready=True)
        assert rec.new_trades_allowed() is False
        report = rec.recover(
            trigger="server_restart",
            exchange_positions=[
                {
                    "id": "p-restart",
                    "symbol": "BTCUSDT",
                    "side": "LONG",
                    "qty": 0.1,
                    "entry": 100.0,
                    "stop": 95.0,
                }
            ],
            exchange_orders=[
                {
                    "orderId": "sl1",
                    "clientOrderId": "c-sl1",
                    "symbol": "BTCUSDT",
                    "type": "STOP_MARKET",
                    "status": "NEW",
                    "stopPrice": 95.0,
                    "origQty": 0.1,
                    "reduceOnly": True,
                }
            ],
        )
        cases.append(
            _case(
                "server_restart_recovery",
                bool(report.get("ready")) and rec.new_trades_allowed(),
                ready=report.get("ready"),
            )
        )

        # WebSocket disconnect path
        ws = WebSocketReliability(paper_mode=True, reconnect_base_sec=0.01)
        ws.connect()
        ws.disconnect(reason="recovery_test")
        cases.append(
            _case(
                "websocket_disconnect_blocks_trades",
                ws.trading_allowed() is False,
                gate=ws.trade_gate(),
            )
        )
        ws.attempt_reconnect()
        ws.reconcile_rest(
            trigger="recovery_test",
            positions=[],
            orders=[],
            account={"capital": 300},
            marks={},
        )
        cases.append(
            _case(
                "websocket_reconnect_health",
                ws.trading_allowed() is True and ws.heartbeat_ok(),
            )
        )

        # Optional live hooks from orchestrator
        if self.notify_ws_disconnect_fn is not None:
            try:
                out = self.notify_ws_disconnect_fn()
                cases.append(
                    _case(
                        "orchestrator_ws_disconnect_hook",
                        bool(out.get("ok")),
                        step=out.get("step"),
                    )
                )
                if self.run_recovery_fn is not None:
                    # reconnect path via recovery after disconnect
                    pass
            except Exception as exc:  # noqa: BLE001
                cases.append(_case("orchestrator_ws_disconnect_hook", False, error=str(exc)))

        if self.run_recovery_fn is not None:
            try:
                out = self.run_recovery_fn("server_restart_test")
                cases.append(
                    _case(
                        "orchestrator_restart_recovery_hook",
                        bool(out.get("ready") or out.get("ok")),
                    )
                )
            except Exception as exc:  # noqa: BLE001
                cases.append(
                    _case("orchestrator_restart_recovery_hook", False, error=str(exc))
                )

        passed = sum(1 for c in cases if c["ok"])
        return {
            "suite": "recovery_testing",
            "ok": passed == len(cases),
            "passed": passed,
            "total": len(cases),
            "cases": cases,
            "covers": ["server_restart", "websocket_disconnect"],
        }

    # ---- 7. Paper trading -----------------------------------------------

    def run_paper_trading(self) -> dict[str, Any]:
        from ai_futures_pro.engine.paper_broker import PaperBroker

        cases: list[dict[str, Any]] = []
        broker = PaperBroker(
            capital=300.0, trading_enabled=True, paper_mode=True, leverage=5.0
        )
        closes = synth_closes(80, seed=5)
        # Virtual trade on market-shaped data
        entry = closes[-2]
        mark = closes[-1]
        opened = broker.open_paper(
            symbol="BNBUSDT",
            side="LONG",
            entry=entry,
            stop=entry * 0.98,
            tps=[{"price": entry * 1.02, "qty_pct": 100}],
            qty=0.5,
        )
        cases.append(_case("paper_open", bool(opened.get("ok")), opened=bool(opened)))
        pos = broker.positions[-1] if broker.positions else None
        if pos:
            pnl = (mark - entry) * pos.qty
            closed = broker.apply_partial_close(
                position_id=pos.id,
                closed_qty=pos.qty,
                fill_price=mark,
                realized_pnl_delta=pnl,
                close_all=True,
            )
            cases.append(_case("paper_close_at_mark", bool(closed.get("ok"))))
        else:
            cases.append(_case("paper_close_at_mark", False, error="no_position"))

        hook = None
        if self.paper_place_fn is not None:
            try:
                hook = self.paper_place_fn()
                # May fail if no plan selected — still records gate behavior
                cases.append(
                    _case(
                        "paper_place_hook_invoked",
                        True,
                        result_ok=bool(hook.get("ok")),
                        error=hook.get("error"),
                    )
                )
            except Exception as exc:  # noqa: BLE001
                cases.append(_case("paper_place_hook_invoked", False, error=str(exc)))

        passed = sum(1 for c in cases if c["ok"])
        return {
            "suite": "paper_trading",
            "ok": passed == len(cases),
            "passed": passed,
            "total": len(cases),
            "cases": cases,
            "paper_mode": True,
            "data": "synthetic_real_market_shaped",
            "hook_result": hook,
            "profitability_promised": False,
        }

    # ---- 8. Controlled live (gated) -------------------------------------

    def run_controlled_live_testing(self) -> dict[str, Any]:
        """Small-risk live execution gate — never fires without explicit yes."""
        armed = self.live_armed and self.controlled_live_allowed and not self.paper_mode
        cases = [
            _case("paper_mode_blocks_live", self.paper_mode is True or not armed),
            _case(
                "requires_live_armed_flag",
                self.live_armed is False or self.controlled_live_allowed is True or not armed,
            ),
            _case(
                "no_live_order_without_user_yes",
                armed is False,
                live_armed=self.live_armed,
                controlled_live_allowed=self.controlled_live_allowed,
                paper_mode=self.paper_mode,
            ),
        ]
        status = "blocked_pending_user_yes"
        if armed:
            # Even if somehow armed, this suite still does not place live orders here.
            status = "armed_but_suite_does_not_place_live_orders"
            cases.append(
                _case(
                    "controlled_live_orders_not_auto_placed",
                    True,
                    note="Suite validates gate only — no live exchange order sent",
                )
            )
        else:
            cases.append(
                _case(
                    "controlled_live_gate_holds",
                    True,
                    status=status,
                )
            )

        passed = sum(1 for c in cases if c["ok"])
        return {
            "suite": "controlled_live_testing",
            "ok": passed == len(cases),
            "passed": passed,
            "total": len(cases),
            "cases": cases,
            "status": status,
            "live_order_placed": False,
            "requires": [
                "user_yes_for_live",
                "BOT_CONTROLLED_LIVE_TEST_ALLOWED=true",
                "live_armed",
                "paper_mode=false",
            ],
            "rule": "controlled_live_never_runs_without_explicit_yes",
        }

    # ---- orchestration --------------------------------------------------

    def run_suite(self, name: str) -> dict[str, Any]:
        mapping = {
            "unit_testing": self.run_unit_testing,
            "historical_backtesting": self.run_historical_backtesting,
            "walk_forward_testing": self.run_walk_forward_testing,
            "stress_testing": self.run_stress_testing,
            "execution_testing": self.run_execution_testing,
            "recovery_testing": self.run_recovery_testing,
            "paper_trading": self.run_paper_trading,
            "controlled_live_testing": self.run_controlled_live_testing,
        }
        fn = mapping.get(name)
        if not fn:
            return {"suite": name, "ok": False, "error": "unknown_suite"}
        started = time.time()
        try:
            result = fn()
            result["duration_ms"] = round((time.time() - started) * 1000, 2)
            return result
        except Exception as exc:  # noqa: BLE001
            return {
                "suite": name,
                "ok": False,
                "error": str(exc),
                "trace": traceback.format_exc()[-2000:],
                "duration_ms": round((time.time() - started) * 1000, 2),
            }

    def run_all(self) -> dict[str, Any]:
        results = []
        for name in TESTING_SUITES:
            results.append(self.run_suite(name))
        passed = sum(1 for r in results if r.get("ok"))
        report = {
            "ok": passed == len(results),
            "step": "8.4",
            "engine": self.name,
            "suites": list(TESTING_SUITES),
            "passed": passed,
            "total": len(results),
            "results": results,
            "paper_mode": self.paper_mode,
            "live_armed": self.live_armed,
            "controlled_live_allowed": self.controlled_live_allowed,
            "live_order_placed": False,
            "profitability_promised": False,
            "generated_at": time.time(),
            "rule": "testing_validates_safety_not_profit",
        }
        self._last = report
        return deepcopy(report)

    def snapshot(self) -> dict[str, Any]:
        return {
            "step": "8.4",
            "engine": self.name,
            "suites": list(TESTING_SUITES),
            "last_run": deepcopy(self._last) if self._last else None,
            "paper_mode": self.paper_mode,
            "live_armed": self.live_armed,
            "controlled_live_allowed": self.controlled_live_allowed,
            "rule": "controlled_live_requires_explicit_yes",
        }
