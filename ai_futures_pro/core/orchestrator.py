"""Core orchestrator — wires Phase 2 engines with candle/event/interval triggers."""

from __future__ import annotations

import threading
import time
from typing import Any

from ai_futures_pro.audit.engine import AuditEngine
from ai_futures_pro.analysis.candle_behavior import HTF_MAP
from ai_futures_pro.analysis.multi_timeframe import MTF_HIERARCHY, MTF_LIMITS
from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.config.settings import Settings
from ai_futures_pro.core.events import EventBus
from ai_futures_pro.core.scheduler import SchedulePolicy
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.engine.paper_broker import PaperBroker
from ai_futures_pro.engine.dynamic_rr import apply_dynamic_rr_to_plan
from ai_futures_pro.engine.position_plan import build_scaled_plan
from ai_futures_pro.execution.engine import ExecutionEngine
from ai_futures_pro.execution.multi_entry import MultiEntryEngine
from ai_futures_pro.execution.multi_tp import MultiTPEngine
from ai_futures_pro.execution.position_recovery import PositionRecovery
from ai_futures_pro.execution.safety import TradeExecutionSafety, SAFETY_CHECKS
from ai_futures_pro.execution.stop_loss import StopLossManager
from ai_futures_pro.performance.history import TradeHistoryStore
from ai_futures_pro.risk.control_center import RiskControlCenter
from ai_futures_pro.strategy.registry import StrategyManager
from ai_futures_pro.futures_intel.engine import FuturesIntelligenceEngine
from ai_futures_pro.liquidity.engine import LiquidityEngine
from ai_futures_pro.market_data.binance_private import BinancePrivateClient
from ai_futures_pro.market_data.binance_public import BinancePublicClient
from ai_futures_pro.market_data.engine import MarketDataEngine
from ai_futures_pro.market_data.ws_reliability import WebSocketReliability
from ai_futures_pro.realtime.pusher_bridge import PusherBridge
from ai_futures_pro.order_flow.engine import OrderFlowEngine
from ai_futures_pro.architecture.free_only import FreeOnlyArchitecture
from ai_futures_pro.launch.production import ProductionLaunch
from ai_futures_pro.testing.center import TestingCenter
from ai_futures_pro.positions.manager import PositionManager
from ai_futures_pro.price_action.engine import PriceActionEngine
from ai_futures_pro.risk.engine import RiskEngine
from ai_futures_pro.scanner.selective import SelectiveScanner
from ai_futures_pro.security.api_security import ApiKeyPermissionPolicy, ApiSecurityCenter
from ai_futures_pro.security.secrets_vault import SecretsVault
from ai_futures_pro.storage.cache import build_cache
from ai_futures_pro.storage.db import build_store
from ai_futures_pro.technical.engine import TechnicalEngine


class CoreOrchestrator:
    """Single composition root for Phase 2 engines."""

    VERSION = "0.9.3"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.policy = SchedulePolicy(
            primary_timeframe=settings.primary_timeframe,
            scan_interval_sec=settings.scan_interval_sec,
            futures_intel_interval_sec=settings.futures_intel_interval_sec,
            position_mark_interval_sec=settings.position_mark_interval_sec,
        )
        self.bus = EventBus()
        self.cache = build_cache(settings.redis_url)
        self.store = build_store(settings.data_dir, settings.database_url)
        # Step 8.2 — encrypt exchange API credentials at rest
        self.secrets_vault = SecretsVault.open(
            settings.data_dir / "api_secrets.enc.json",
            settings.secrets_master_key,
        )
        self.secrets_vault.ingest_env(
            binance_api_key=settings.binance_api_key,
            binance_api_secret=settings.binance_api_secret,
            coinglass_api_key=settings.coinglass_api_key,
        )
        db_paths = []
        if hasattr(self.store, "path"):
            db_paths.append(str(self.store.path))
        self.api_security = ApiSecurityCenter(
            vault=self.secrets_vault,
            permissions=ApiKeyPermissionPolicy(
                withdrawals_enabled=False,
                futures_enabled=True,
                reading_enabled=True,
                spot_enabled=False,
                transfer_enabled=False,
                source="paper_policy",
            ),
            require_https=settings.require_https,
            https_allow_private=settings.https_allow_private,
            ip_whitelist_raw=settings.admin_ip_whitelist,
            trust_proxy=settings.trust_proxy_headers,
            db_paths=db_paths,
        )
        self.api_security.harden_databases()
        self.client = BinancePublicClient(settings.futures_rest)
        self.private = BinancePrivateClient(
            self.secrets_vault.get("binance_api_key") or settings.binance_api_key,
            self.secrets_vault.get("binance_api_secret") or settings.binance_api_secret,
            base_url=settings.futures_rest,
        )
        self.pusher = PusherBridge()
        # Step 8.3 — WebSocket reliability (reconnect/heartbeat/gap/dedupe/reconcile)
        self.ws_reliability = WebSocketReliability(paper_mode=settings.paper_mode)
        # Live Binance combined streams (mark + kline) — feeds reliability + fast analysis
        from ai_futures_pro.market_data.binance_ws import BinanceFuturesWS

        self.binance_ws = BinanceFuturesWS(
            on_event=self._on_binance_ws_event,
            primary_tf=settings.primary_timeframe,
        )
        # Step 8.4 — Testing Center (hooks filled after methods exist via lazy bind)
        self.testing = TestingCenter(
            paper_mode=settings.paper_mode,
            live_armed=settings.live_armed,
            controlled_live_allowed=settings.controlled_live_test_allowed
            or settings.user_live_yes,
        )
        # Step 8.5 — Production Launch (user yes from env / persisted approvals)
        self.launch = ProductionLaunch(
            data_dir=settings.data_dir,
            paper_mode=settings.paper_mode,
            trading_enabled=settings.trading_enabled,
            live_armed=settings.live_armed,
            user_live_yes=settings.user_live_yes,
        )
        if settings.user_live_yes:
            self.launch.set_user_live_yes(True, actor="env_BOT_USER_LIVE_YES")
        # Step 8.6 — Free / Zero Paid Subscription Architecture
        self.free_architecture = FreeOnlyArchitecture()
        # Upgrade 2 — Late Entry / missed-setup FOMO tracker (in-memory)
        from ai_futures_pro.decision.late_entry import MissedEntryTracker

        self.missed_entries = MissedEntryTracker()

        self.market_data = MarketDataEngine(self.client, self.cache)
        self.candles = CandleEngine()
        self.technical = TechnicalEngine()
        self.price_action = PriceActionEngine()
        self.liquidity = LiquidityEngine()
        self.order_flow = OrderFlowEngine()
        self.futures_intel = FuturesIntelligenceEngine(
            self.client,
            self.cache,
            coinglass_api_key=settings.coinglass_api_key,
            ttl_sec=float(settings.futures_intel_interval_sec),
            force_orders_fn=lambda sym: self.binance_ws.recent_force_orders(
                sym, limit=80
            ),
        )
        from ai_futures_pro.models.engine import AIModelEngine

        self.ai_models = AIModelEngine(data_dir=settings.data_dir)
        self.decision = AIDecisionEngine(
            min_confirmations=settings.min_confirmations,
            candle=self.candles,
            technical=self.technical,
            price_action=self.price_action,
            liquidity=self.liquidity,
            order_flow=self.order_flow,
            ai_models=self.ai_models,
        )
        self.risk = RiskEngine(
            capital=settings.initial_capital_usdt,
            max_daily_loss_pct=settings.max_daily_loss_pct,
            risk_per_trade_pct=settings.risk_per_trade_pct,
            leverage=settings.position_leverage,
        )
        self.broker = PaperBroker(
            capital=settings.initial_capital_usdt,
            trading_enabled=settings.trading_enabled,
            paper_mode=settings.paper_mode,
            position_mode="ONE_WAY",
            leverage=settings.position_leverage,
        )
        # Step 8.5 — unlimited averaging disabled in conservative profile
        self.execution_safety = TradeExecutionSafety(allow_add_to_same_side=False)
        self.execution = ExecutionEngine(
            self.broker,
            live_armed=settings.live_armed,
            live_orders_enabled=settings.live_orders_enabled,
            user_live_yes=settings.user_live_yes or self.launch.user_live_yes,
            private_client=self.private,
            safety=self.execution_safety,
            exchange_info_fn=self.client.exchange_info,
        )
        self.multi_entry = MultiEntryEngine()
        self.multi_tp = MultiTPEngine()
        self.stop_loss_mgr = StopLossManager()
        self.positions = PositionManager(
            self.broker,
            self.market_data.mark_price,
            multi_tp=self.multi_tp,
            stop_loss=self.stop_loss_mgr,
        )
        # Best-effort warm of exchange filters (paper still uses defaults on failure)
        try:
            self.execution.set_exchange_info(self.client.exchange_info())
        except Exception:  # noqa: BLE001
            pass
        self.recovery = PositionRecovery(block_new_trades_until_ready=True)
        self.strategies = StrategyManager(data_dir=settings.data_dir)
        self.risk_controls = RiskControlCenter(
            data_dir=settings.data_dir,
            defaults={
                "risk_per_trade_pct": settings.risk_per_trade_pct,
                "max_daily_loss_pct": settings.max_daily_loss_pct,
                "position_leverage": settings.position_leverage,
            },
        )
        # Inflated daily/loss counters permanently blocked place — heal on boot.
        try:
            self._rcc_heal = self.risk_controls.heal_runtime_counters(
                force_clear_if_over_limit=True
            )
        except Exception:  # noqa: BLE001
            self._rcc_heal = {"ok": False}
        # Align RiskEngine with persisted admin limits
        self.risk.risk_per_trade_pct = float(
            self.risk_controls.limits.get(
                "maximum_risk_per_trade_pct", settings.risk_per_trade_pct
            )
        )
        self.risk.max_risk_per_trade_pct = self.risk.risk_per_trade_pct
        self.risk.max_daily_loss_pct = float(
            self.risk_controls.limits.get(
                "maximum_daily_loss_pct", settings.max_daily_loss_pct
            )
        )
        self.risk.leverage = float(
            self.risk_controls.limits.get(
                "maximum_leverage", settings.position_leverage
            )
        )
        self.broker.leverage = self.risk.leverage
        self.trade_history = TradeHistoryStore(
            data_dir=settings.data_dir,
            start_equity=float(settings.initial_capital_usdt),
        )
        from ai_futures_pro.decision.gate_intelligence import GateIntelligenceStore

        self.gate_intelligence = GateIntelligenceStore(data_dir=settings.data_dir)
        self.audit = AuditEngine(self.store)
        self.last_recovery: dict[str, Any] | None = None

        self.watchlist: list[dict[str, Any]] = []
        self.trade_candidates: list[dict[str, Any]] = []
        self.last_scan: dict[str, Any] = {}
        self.selected: str | None = None
        self.detail: dict[str, Any] | None = None
        self.klines: list[list[Any]] = []
        self.error: str | None = None
        self.architecture = self._architecture_map()

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_scan_ts: float | None = None
        self._last_detail_candle_open: int | None = None
        self._last_intel_ts: float | None = None
        self._last_pos_ts: float | None = None
        self._last_live_sync_ts: float | None = None
        self._live_account_cache: dict[str, Any] = {}
        self._last_auto_place: dict[str, Any] | None = None
        self._deep_scan_lock = threading.Lock()

        # Bind Step 8.4 testing hooks now that recovery / place paths exist
        self.testing.paper_place_fn = self.paper_place_selected
        self.testing.notify_ws_disconnect_fn = self.notify_websocket_disconnect
        self.testing.run_recovery_fn = lambda trigger: self.run_position_recovery(
            trigger=trigger
        )
        # Step 8.5 — apply $300 conservative risk limits (proposed initial, not a guarantee)
        try:
            self.launch.apply_to_risk_center(
                self.risk_controls, capital=float(settings.initial_capital_usdt)
            )
            self.risk.risk_per_trade_pct = float(
                self.risk_controls.limits.get("maximum_risk_per_trade_pct", 0.5)
            )
            self.risk.max_risk_per_trade_pct = self.risk.risk_per_trade_pct
            self.risk.max_daily_loss_pct = float(
                self.risk_controls.limits.get("maximum_daily_loss_pct", 2.0)
            )
            # Env BOT_POSITION_LEVERAGE is operating leverage — keep RCC max in sync
            # so place is never blocked by stale conservative 3x after a 5x .env.
            env_lev = float(settings.position_leverage or 5.0)
            self.risk_controls.limits["maximum_leverage"] = env_lev
            try:
                self.risk_controls._persist()
            except Exception:  # noqa: BLE001
                pass
            self.risk.leverage = env_lev
            self.broker.leverage = env_lev
        except Exception:  # noqa: BLE001
            pass

        # Symbol → unix ts of last confirmed live entry (score-exit grace)
        self._entry_opened_at: dict[str, float] = {}

    def _architecture_map(self) -> dict[str, str]:
        return {
            "Market Data Engine": self.market_data.name,
            "Candle Engine": self.candles.name,
            "Candle Anatomy 3.1": "candle_behavior_v1",
            "Market Structure 3.2": "market_structure_v2",
            "Liquidity & SMC 3.3": "liquidity_smart_money_v1",
            "Technical Indicators 3.4": "technical_indicator_v1",
            "Multi-Timeframe 3.5": "multi_timeframe_v1",
            "Futures Data 4.1": "futures_data_collection_v1",
            "Special Signals 4.2": "special_signal_v1",
            "Liquidation Heatmap 4.3": "liquidation_heatmap_v1",
            "Data Quality 4.4": "data_quality_v1",
            "Futures Intelligence": self.futures_intel.name,
            "Technical Engine": self.technical.name,
            "Price Action Engine": self.price_action.name,
            "Liquidity Engine": self.liquidity.name,
            "Order Flow Engine": self.order_flow.name,
            "AI Decision Engine": self.decision.name,
            "AI Scanner 5": "ai_market_wide_scanner_v1",
            "Market-Wide Scanner 5.1": "ai_market_wide_scanner_v1",
            "AI Scoring 5.2": "ai_scoring_model_v1",
            "Trade Decision 5.3": "ai_trade_decision_v1",
            "AI Model 5.4": "ai_model_stack_v1",
            "Rule-based Engine": "rule_based_engine_v1",
            "ML Setup Classifier": "ml_setup_classifier_v1",
            "Ensemble Engine": "ensemble_engine_v1",
            "Probability Calibration": "calibration_store_v1",
            "Coin Scanner": "ai_market_wide_scanner_v1",
            "Execution Brain 6": "expert_trade_execution_v1",
            "Position Sizing 6.1": "position_sizing_v1",
            "Multi-Entry Engine 6.2": self.multi_entry.name,
            "Multi-TP Engine 6.3": self.multi_tp.name,
            "Stop Loss Management 6.4": self.stop_loss_mgr.name,
            "Trade Execution Safety 6.5": self.execution_safety.name,
            "Position Recovery 6.6": self.recovery.name,
            "Admin Control Center 7.1": "admin_control_center_v1",
            "AI Analysis Page 7.2": "ai_analysis_page_v1",
            "Live Trading Page 7.3": "live_trading_page_v1",
            "Strategy Management 7.4": self.strategies.name,
            "Risk Control Center 7.5": self.risk_controls.name,
            "Trade History & Performance 7.6": self.trade_history.name,
            "Admin Authentication 8.1": "admin_auth_v1",
            "API Security 8.2": "api_security_v1",
            "WebSocket Reliability 8.3": self.ws_reliability.name,
            "Testing Center 8.4": self.testing.name,
            "Production Launch 8.5": self.launch.name,
            "Free Architecture 8.6": self.free_architecture.name,
            "Risk Engine": self.risk.name,
            "Execution Engine": self.execution.name,
            "Position Manager": self.positions.name,
            "Admin API": "fastapi_dashboard",
            "Audit Engine": self.audit.name,
            "Cache": self.cache.backend,
            "Database": self.store.backend,
            "Schedule": "candle_close_event_interval",
        }

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        # Step 6.6 — recover before accepting new trades (bot may have been down)
        try:
            self.run_position_recovery(trigger="server_restart")
        except Exception as exc:  # noqa: BLE001
            self.recovery.block_new_trades(f"recovery_failed:{exc}")
            self.audit.log_action("position_recovery_error", {"error": str(exc)})
        # Step 8.3 — bring up WS reliability streams (paper-simulated when paper_mode)
        try:
            self.ws_reliability.connect()
            self._ws_rest_reconcile(trigger="orchestrator_start")
        except Exception as exc:  # noqa: BLE001
            self.ws_reliability.disconnect(reason=f"start_failed:{exc}")
            self.recovery.block_new_trades(f"ws_start_failed:{exc}")
            self.audit.log_action("ws_reliability_start_error", {"error": str(exc)})
        # Live Binance mark/kline streams (strong WS) — REST still used for full analysis
        try:
            boot_syms = ["BTCUSDT"]
            if self.selected:
                boot_syms.append(str(self.selected).upper())
            self.binance_ws.start(boot_syms)
            self.ws_reliability.connect(
                stream="binance:fstream:mark+kline",
                private_stream="private:order",
                simulated=False,
            )
        except Exception as exc:  # noqa: BLE001
            self.audit.log_action("binance_ws_start_error", {"error": str(exc)})
        self.audit.log_action(
            "orchestrator_start",
            {
                "version": self.VERSION,
                "architecture": self.architecture,
                "recovery": (self.last_recovery or {}).get("ready"),
                "new_trades_blocked": not self.recovery.new_trades_allowed(),
                "ws_connected": self.ws_reliability.health().get("connected"),
            },
        )
        # Heal paper/ghost locals against exchange (live) so UI/gates match reality
        try:
            if self._live_orders_active():
                self.sync_exchange_positions_orders(force=True, cancel_orphans=True)
                self.live_trading_page()
        except Exception as exc:  # noqa: BLE001
            self.audit.log_action("live_position_heal_error", {"error": str(exc)})

        # Seed pair list immediately so Market UI is never blank while first deep scan runs
        def _boot_seed() -> None:
            for attempt in range(4):
                try:
                    out = self.seed_watchlist_from_ticker(
                        trigger=f"orchestrator_start:{attempt}"
                    )
                    if out.get("ok") and (out.get("watchlist_size") or 0) > 0:
                        return
                except Exception as exc:  # noqa: BLE001
                    self.audit.log_action(
                        "watchlist_seed_error", {"error": str(exc), "attempt": attempt}
                    )
                time.sleep(1.5 * (attempt + 1))

        threading.Thread(target=_boot_seed, name="afp-boot-seed", daemon=True).start()
        self._thread = threading.Thread(target=self._loop, name="afp-core", daemon=True)
        self._thread.start()

    @staticmethod
    def _sort_watchlist_by_score(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep top-N volume universe, but list highest setup scores first."""

        def _score(r: dict[str, Any]) -> float:
            try:
                return float(r.get("setup_score") if r.get("setup_score") is not None else r.get("score") or 0)
            except (TypeError, ValueError):
                return 0.0

        def _vol(r: dict[str, Any]) -> float:
            try:
                return float(r.get("quote_volume") or 0)
            except (TypeError, ValueError):
                return 0.0

        return sorted(
            list(rows or []),
            key=lambda r: (
                -_score(r),
                0 if r.get("should_trade") or r.get("selected_for_trade") else 1,
                0 if str(r.get("decision") or "").upper() in {"LONG", "SHORT"} else 1,
                -_vol(r),
            ),
        )

    @staticmethod
    def _slim_watch_row(w: dict[str, Any]) -> dict[str, Any]:
        """UI/state payload only — drop fat analysis blobs that froze the Market page."""
        setup = w.get("setup_score")
        if setup is None:
            setup = w.get("score") or 0
        return {
            "symbol": w.get("symbol"),
            "decision": w.get("decision") or "WAIT",
            "score": float(setup or 0),
            "setup_score": float(setup or 0),
            "priority": w.get("priority") or 0,
            "last_close": w.get("last_close"),
            "quote_volume": w.get("quote_volume"),
            "change_pct": w.get("change_pct"),
            "should_trade": bool(w.get("should_trade") or w.get("selected_for_trade")),
            "selected_for_trade": bool(w.get("selected_for_trade")),
            "filter_passed": bool(w.get("filter_passed")),
            "classification": w.get("classification_label") or w.get("classification"),
            "pass": w.get("pass"),
            "watchlist_soft_fill": bool(w.get("watchlist_soft_fill")),
            "provisional_setup": bool(w.get("provisional_setup")),
            "reasons": list(w.get("reasons") or [])[:3],
        }

    @staticmethod
    def _slim_detail_for_state(detail: dict[str, Any] | None) -> dict[str, Any] | None:
        """Strip heavy layers from /api/state — full report stays on /api/analysis."""
        if not detail:
            return detail
        rep = detail.get("report")
        slim_rep = None
        if isinstance(rep, dict):
            ai = rep.get("ai_score") or rep.get("scoring") or {}
            total = ai.get("total") if isinstance(ai, dict) else None
            layers = rep.get("layers") if isinstance(rep.get("layers"), dict) else {}
            tech = rep.get("technical") or layers.get("technical") or {}
            ind = (tech.get("indicators") if isinstance(tech, dict) else {}) or {}
            slim_ind = {
                k: ind.get(k)
                for k in (
                    "ema9",
                    "ema21",
                    "ema50",
                    "ema200",
                    "rsi14",
                    "macd_hist",
                    "atr14",
                    "vwap",
                    "adx",
                    "stoch_rsi_k",
                    "rel_volume",
                )
                if ind.get(k) is not None
            }
            fi = rep.get("futures_intel") or layers.get("futures_intel") or {}
            fd = (
                rep.get("futures_data")
                or layers.get("futures_data")
                or (fi.get("fields") if isinstance(fi, dict) else {})
                or {}
            )
            # Compact futures fields for Step 4.1 — keep Analysis panels alive on state polls
            slim_fd = {}
            if isinstance(fd, dict):
                for key in (
                    "open_interest",
                    "funding_rate",
                    "long_short_ratio",
                    "taker_buy_sell",
                    "cvd",
                    "order_book",
                    "basis",
                    "liquidations",
                ):
                    row = fd.get(key)
                    if isinstance(row, dict):
                        slim_fd[key] = {
                            kk: row.get(kk)
                            for kk in list(row.keys())[:14]
                            if not isinstance(row.get(kk), (list, dict))
                            or kk
                            in {
                                "global",
                                "top_accounts",
                                "top_positions",
                                "imbalance",
                            }
                        }
                        # keep nested global L/S scalars only
                        if key == "long_short_ratio":
                            for nest in ("global", "top_accounts", "top_positions"):
                                nv = row.get(nest)
                                if isinstance(nv, dict):
                                    slim_fd[key][nest] = {
                                        nk: nv.get(nk)
                                        for nk in (
                                            "long_short_ratio",
                                            "long_pct",
                                            "short_pct",
                                        )
                                        if nv.get(nk) is not None
                                    }
            sig = (
                rep.get("special_signals")
                or layers.get("special_signals")
                or (fi.get("special_signals") if isinstance(fi, dict) else {})
                or {}
            )
            slim_sig = None
            if isinstance(sig, dict) and sig:
                primary = sig.get("primary") if isinstance(sig.get("primary"), dict) else {}
                slim_sig = {
                    "price_dir": sig.get("price_dir"),
                    "oi_dir": sig.get("oi_dir"),
                    "places_trade": bool(sig.get("places_trade")),
                    "crowding_risks": list(sig.get("crowding_risks") or [])[:4],
                    "primary": {
                        "condition": primary.get("condition"),
                        "interpretation": primary.get("interpretation"),
                        "price_dir": primary.get("price_dir"),
                        "oi_dir": primary.get("oi_dir"),
                        "places_trade": primary.get("places_trade"),
                    }
                    if primary
                    else {},
                    "note": sig.get("note"),
                }
            heat = (
                rep.get("liquidation_heatmap")
                or layers.get("liquidation_heatmap")
                or {}
            )
            slim_heat = None
            if isinstance(heat, dict) and heat:
                ex = heat.get("example") if isinstance(heat.get("example"), dict) else {}
                assess = (
                    heat.get("assessment")
                    if isinstance(heat.get("assessment"), dict)
                    else {}
                )
                rev = heat.get("reversal") if isinstance(heat.get("reversal"), dict) else {}
                slim_heat = {
                    "price": heat.get("price"),
                    "example": {
                        "current_price": ex.get("current_price"),
                        "upside_liquidity_zone": ex.get("upside_liquidity_zone"),
                        "downside_liquidity_zone": ex.get("downside_liquidity_zone"),
                    }
                    if ex
                    else {},
                    "assessment": {
                        "likely_direction": assess.get("likely_direction"),
                        "sweep_probability": assess.get("sweep_probability"),
                    }
                    if assess
                    else {},
                    "reversal": {
                        "sweep_detected": rev.get("sweep_detected"),
                        "reversal_ready": rev.get("reversal_ready"),
                    }
                    if rev
                    else {},
                    "data_quality": {
                        "is_real_exchange_liq_book": (
                            (heat.get("data_quality") or {}).get(
                                "is_real_exchange_liq_book"
                            )
                            if isinstance(heat.get("data_quality"), dict)
                            else False
                        )
                    },
                    "disclaimer": heat.get("disclaimer"),
                }
            dq = (
                rep.get("data_quality")
                or layers.get("data_quality")
                or (fi.get("data_quality") if isinstance(fi, dict) else {})
                or {}
            )
            slim_dq = None
            if isinstance(dq, dict) and dq:
                srcs = dq.get("sources") if isinstance(dq.get("sources"), dict) else {}
                # keep a few critical source rows only
                keep_src = {}
                for name in list(dq.get("critical_sources") or [])[:6] or list(srcs)[:6]:
                    row = srcs.get(name) if isinstance(srcs, dict) else None
                    if isinstance(row, dict):
                        keep_src[name] = {
                            k: row.get(k)
                            for k in (
                                "source",
                                "api_availability",
                                "last_updated_iso",
                                "data_delay_sec",
                                "source_reliability",
                                "fallback_provider",
                                "used_fallback",
                                "ok",
                            )
                            if row.get(k) is not None
                        }
                slim_dq = {
                    "cancel_signal": dq.get("cancel_signal"),
                    "missing_critical": list(dq.get("missing_critical") or [])[:8],
                    "critical_sources": list(dq.get("critical_sources") or [])[:8],
                    "sources": keep_src,
                    "fill_missing_with_estimates": bool(
                        dq.get("fill_missing_with_estimates")
                        or dq.get("fills_missing_with_estimates")
                    ),
                    "note": dq.get("note"),
                }
            mtf = rep.get("multi_timeframe") or layers.get("multi_timeframe") or {}
            slim_mtf = None
            if isinstance(mtf, dict) and mtf:
                slim_mtf = {
                    "classification": mtf.get("classification") or {},
                    "readings": list(mtf.get("readings") or [])[-5:],
                }
            slim_rep = {
                "symbol": rep.get("symbol"),
                "decision": rep.get("decision"),
                "score": rep.get("score") or total,
                "setup_score": rep.get("setup_score") or total,
                "should_trade": rep.get("should_trade"),
                "classification": rep.get("classification_label")
                or rep.get("classification"),
                "risk_class": rep.get("risk_class"),
                "risk_size_mult": rep.get("risk_size_mult"),
                "last_close": rep.get("last_close"),
                "reasons": list(rep.get("reasons") or [])[:6],
                "confirm_score": rep.get("confirm_score"),
                "signal_cancelled": rep.get("signal_cancelled"),
                "candle_source": rep.get("candle_source"),
                "entry_confirmation": rep.get("entry_confirmation"),
                "risk_reward": rep.get("risk_reward"),
                "invalidation": rep.get("invalidation"),
                "technical": {
                    "indicators": slim_ind,
                    "tech_score": (tech or {}).get("tech_score")
                    if isinstance(tech, dict)
                    else None,
                    "feature_selection": {
                        "selected": list(
                            ((tech or {}).get("feature_selection") or {}).get(
                                "selected"
                            )
                            or []
                        )[:10],
                        "dropped_as_redundant": list(
                            ((tech or {}).get("feature_selection") or {}).get(
                                "dropped_as_redundant"
                            )
                            or []
                        )[:6],
                    }
                    if isinstance(tech, dict) and tech.get("feature_selection")
                    else None,
                }
                if slim_ind
                else None,
                "futures_data": slim_fd or None,
                "special_signals": slim_sig,
                "liquidation_heatmap": slim_heat,
                "data_quality": slim_dq,
                "multi_timeframe": slim_mtf,
                "spot_trade_freq": (
                    {
                        "surge": bool((rep.get("spot_trade_freq") or {}).get("surge")),
                        "ratio": (rep.get("spot_trade_freq") or {}).get("ratio"),
                        "current_tps": (rep.get("spot_trade_freq") or {}).get(
                            "current_tps"
                        ),
                        "baseline_tps": (rep.get("spot_trade_freq") or {}).get(
                            "baseline_tps"
                        ),
                        "aggressor": (rep.get("spot_trade_freq") or {}).get(
                            "aggressor"
                        ),
                        "status": (rep.get("spot_trade_freq") or {}).get("status"),
                    }
                    if isinstance(rep.get("spot_trade_freq"), dict)
                    and rep.get("spot_trade_freq")
                    else None
                ),
                "trade_decision": {
                    "should_trade": (rep.get("trade_decision") or {}).get(
                        "should_trade"
                    ),
                    "classification": (rep.get("trade_decision") or {}).get(
                        "classification"
                    ),
                    "setup_score": (rep.get("trade_decision") or {}).get(
                        "setup_score"
                    ),
                }
                if isinstance(rep.get("trade_decision"), dict)
                else None,
            }
        risk_full = detail.get("risk") if isinstance(detail.get("risk"), dict) else {}
        sizing = (
            detail.get("position_sizing")
            if isinstance(detail.get("position_sizing"), dict)
            else (risk_full.get("sizing") if isinstance(risk_full.get("sizing"), dict) else None)
        )
        # Compact sizing for Step 6.1 — keep Analysis panels filled on /api/state polls
        slim_sizing = None
        if sizing:
            slim_sizing = {
                k: sizing.get(k)
                for k in (
                    "risk_per_trade_pct",
                    "risk_usdt",
                    "risk_budget_usdt",
                    "stop_distance",
                    "qty",
                    "notional",
                    "margin_usdt",
                    "leverage",
                    "leverage_increases_risk",
                    "capital",
                    "entry",
                    "stop",
                    "ok",
                    "note",
                    "step",
                    "engine",
                )
                if sizing.get(k) is not None or k in {"ok", "leverage_increases_risk", "note"}
            }
        stop_full = (
            detail.get("stop_mgmt") if isinstance(detail.get("stop_mgmt"), dict) else {}
        )
        atr_v = (
            stop_full.get("atr_validation")
            if isinstance(stop_full.get("atr_validation"), dict)
            else {}
        )
        prot = (
            stop_full.get("protective_order")
            if isinstance(stop_full.get("protective_order"), dict)
            else {}
        )
        me = detail.get("multi_entry") if isinstance(detail.get("multi_entry"), dict) else None
        next_e = detail.get("next_entry") if isinstance(detail.get("next_entry"), dict) else None
        safe = (
            detail.get("execution_safety")
            if isinstance(detail.get("execution_safety"), dict)
            else None
        )
        slim_me = None
        if me:
            slim_me = {
                "total_risk_budget_usdt": me.get("total_risk_budget_usdt"),
                "committed_risk_usdt": me.get("committed_risk_usdt"),
                "remaining_risk_usdt": me.get("remaining_risk_usdt"),
                "fills_guaranteed": bool(me.get("fills_guaranteed")),
                "entries": list(me.get("entries") or [])[:3],
                "note": me.get("note"),
                "step": me.get("step") or "6.2",
            }
        slim_next = None
        if next_e:
            slim_next = {
                "ok": next_e.get("ok"),
                "label": next_e.get("label")
                or (next_e.get("entry") or {}).get("label"),
                "risk_usdt": next_e.get("risk_usdt")
                or (next_e.get("entry") or {}).get("risk_usdt"),
                "qty": next_e.get("qty"),
                "price": next_e.get("price") or (next_e.get("entry") or {}).get("price"),
                "error": next_e.get("error"),
            }
        slim_stop = None
        if stop_full:
            slim_stop = {
                "effective_stop": stop_full.get("effective_stop"),
                "initial_structural_sl": stop_full.get("initial_structural_sl")
                or stop_full.get("structural_stop")
                or stop_full.get("initial_stop"),
                "atr_validation": {
                    "validated_stop": atr_v.get("validated_stop") or atr_v.get("stop"),
                    "atr": atr_v.get("atr"),
                    "ok": atr_v.get("ok"),
                }
                if atr_v
                else {},
                "break_even_armed": bool(
                    stop_full.get("break_even_armed") or stop_full.get("breakeven")
                ),
                "breakeven": stop_full.get("breakeven"),
                "trailing_active": bool(stop_full.get("trailing_active")),
                "trailing_stop": stop_full.get("trailing_stop"),
                "emergency_stop": stop_full.get("emergency_stop"),
                "protective_order": {
                    "order_id": prot.get("order_id")
                    or prot.get("algoId")
                    or prot.get("id"),
                    "quantity": prot.get("quantity") or prot.get("qty"),
                    "status": prot.get("status"),
                }
                if prot
                else {},
                "order_sync_required": stop_full.get("order_sync_required", True),
                "status": stop_full.get("status"),
                "note": stop_full.get("note"),
                "step": stop_full.get("step") or "6.4",
            }
        slim_safe = None
        if safe:
            slim_safe = {
                "step": safe.get("step") or "6.5",
                "engine": safe.get("engine"),
                "confirmation_required": safe.get("confirmation_required", True),
                "assumed_success": bool(safe.get("assumed_success")),
                "confirmed": safe.get("confirmed"),
                "preflight_ok": safe.get("preflight_ok") or safe.get("ok"),
                "checks": list(safe.get("checks") or [])[:12]
                if isinstance(safe.get("checks"), list)
                else safe.get("checks"),
                "note": safe.get("note"),
                "rule": safe.get("rule"),
            }
        slim_risk = None
        if risk_full:
            slim_risk = {
                k: risk_full.get(k)
                for k in (
                    "allowed",
                    "notional",
                    "qty",
                    "risk_usdt",
                    "rr",
                    "error",
                    "reason",
                )
            }
            if slim_sizing:
                slim_risk["sizing"] = slim_sizing
        return {
            "report": slim_rep,
            "plan": detail.get("plan"),
            "risk": slim_risk if slim_risk is not None else detail.get("risk"),
            "position_sizing": slim_sizing,
            "multi_entry": slim_me,
            "next_entry": slim_next,
            "layers_present": detail.get("layers_present"),
            "trade_decision": detail.get("trade_decision")
            if not isinstance(detail.get("trade_decision"), dict)
            else {
                k: detail["trade_decision"].get(k)
                for k in (
                    "should_trade",
                    "classification",
                    "classification_label",
                    "setup_score",
                    "decision",
                )
            },
            "multi_tp": detail.get("multi_tp"),
            "stop_mgmt": slim_stop
            if slim_stop is not None
            else detail.get("stop_mgmt"),
            "execution_safety": slim_safe,
        }

    def seed_watchlist_from_ticker(self, *, trigger: str = "seed") -> dict[str, Any]:
        """Fast top-N pair list from 24h ticker only (no per-pair klines)."""
        try:
            universe = self.market_data.universe(
                max(
                    self.settings.watchlist_size,
                    min(100, self.settings.scan_universe_size),
                ),
                self.settings.min_quote_volume_usdt,
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "trigger": trigger}
        if not universe:
            # Keep any existing pair list — never wipe UI to empty on transient 418
            with self._lock:
                existing = len(self.watchlist or [])
            return {
                "ok": existing > 0,
                "error": "universe_empty_rate_limited",
                "trigger": trigger,
                "watchlist_size": existing,
                "last_scan": dict(self.last_scan or {}),
            }
        # Merge ticker order with prior analyzed rows — never flash WAIT/0 over real scores.
        with self._lock:
            prior = {
                str(w.get("symbol") or "").upper(): dict(w)
                for w in (self.watchlist or [])
                if w.get("symbol")
            }
            # Only keep Adaptive/EDE-confirmed candidates across fast seed
            prior_cands = []
            for c in self.trade_candidates or []:
                if not c.get("should_trade") or c.get("provisional_setup"):
                    continue
                if str(c.get("pass") or "") in {"deep_confirmed", "deep"} or c.get(
                    "entry_reason"
                ):
                    prior_cands.append(dict(c))
            prior_scan = dict(self.last_scan or {})
        rows = []
        for row in universe[: self.settings.watchlist_size]:
            sym = str(row.get("symbol") or "").upper()
            qv = float(row.get("quote_volume") or 0)
            prev = prior.get(sym)
            if prev and str(prev.get("pass") or "") != "ticker_seed":
                merged = dict(prev)
                merged["quote_volume"] = row.get("quote_volume")
                if row.get("change_pct") is not None:
                    merged["change_pct"] = row.get("change_pct")
                if row.get("last") is not None:
                    merged["last_close"] = float(row.get("last") or merged.get("last_close") or 0)
                merged["scan_refreshing"] = True
                # Score bias kept for UI ranking — never flash as trade signal
                # unless already deep-confirmed.
                if str(merged.get("pass") or "") != "deep_confirmed":
                    score_m = float(merged.get("setup_score") or merged.get("score") or 0)
                    sided_m = str(merged.get("decision") or "").upper() in {"LONG", "SHORT"}
                    if merged.get("should_trade") or merged.get("selected_for_trade"):
                        merged["provisional_setup"] = bool(score_m >= 70 and sided_m)
                        merged["should_trade"] = False
                        merged["selected_for_trade"] = False
                        merged["trade_ready"] = False
                rows.append(merged)
            else:
                rows.append(
                    {
                        "symbol": sym,
                        "decision": "WAIT",
                        "score": 0.0,
                        "setup_score": 0.0,
                        "priority": round(qv / 1e9, 6),
                        "last_close": float(row.get("last") or 0),
                        "quote_volume": row.get("quote_volume"),
                        "change_pct": row.get("change_pct"),
                        "should_trade": False,
                        "selected_for_trade": False,
                        "filter_passed": False,
                        "pass": "ticker_seed",
                        "watchlist_soft_fill": True,
                        "scan_refreshing": True,
                        "reasons": ["ticker_seed"],
                    }
                )
        kept_analyzed = sum(
            1 for w in rows if str(w.get("pass") or "") not in {"ticker_seed", ""}
        )
        with self._lock:
            self.watchlist = self._sort_watchlist_by_score(rows)
            # Keep prior trade candidates visible until background full scan finishes
            if prior_cands and not self.trade_candidates:
                self.trade_candidates = prior_cands
            if not self.selected and self.watchlist:
                self.selected = self.watchlist[0]["symbol"]
            self.last_scan = {
                "ts": time.time(),
                "trigger": trigger,
                "ok": True,
                "phase": 5,
                "step": "5.1",
                "universe_size": len(universe),
                "eligible_pairs": len(universe),
                "scanned": int(prior_scan.get("scanned") or prior_scan.get("light_analyzed") or 0),
                "light_analyzed": int(prior_scan.get("light_analyzed") or 0),
                "deep_scanned": int(prior_scan.get("deep_scanned") or 0),
                "watchlist_size": len(rows),
                "actionable": int(prior_scan.get("actionable") or kept_analyzed),
                "trade_candidates": [
                    c.get("symbol") for c in (self.trade_candidates or []) if c.get("symbol")
                ],
                "idle": bool(prior_scan.get("idle", True)),
                "seed_only": kept_analyzed == 0,
                "refreshing": True,
                "kept_analyzed": kept_analyzed,
                "rule": "ticker_seed_merge_keep_scores",
            }
            last = dict(self.last_scan)
        self.bus.publish("scan_complete", last)
        return {"ok": True, "watchlist_size": len(rows), "last_scan": last}

    def stop(self) -> None:
        self._stop.set()
        try:
            self.binance_ws.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.ws_reliability.disconnect(reason="orchestrator_stop")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.audit.log_action("orchestrator_stop", {"version": self.VERSION})
        except Exception:  # noqa: BLE001
            pass
        try:
            self.client.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.store.close()
        except Exception:  # noqa: BLE001
            pass

    def _on_binance_ws_event(self, event: dict[str, Any]) -> None:
        """Ingest live fstream events into reliability + optional candle-close refresh."""
        et = event.get("type")
        sym = str(event.get("symbol") or "").upper() or None
        try:
            if et == "mark_price" and sym and event.get("mark") is not None:
                # seq=None — combined streams are not a single monotonic sequence
                self.ingest_ws_event(
                    event_id=f"mark:{sym}:{event.get('event_time') or event.get('ts')}",
                    seq=None,
                    stream="public:markPrice",
                    payload={
                        "symbol": sym,
                        "mark_price": float(event["mark"]),
                        "index": event.get("index"),
                        "funding": event.get("funding"),
                        "ts": event.get("ts") or time.time(),
                    },
                )
            elif et == "kline" and sym:
                self.ingest_ws_event(
                    event_id=(
                        f"kline:{sym}:{event.get('interval')}:"
                        f"{event.get('start_ms')}:{int(bool(event.get('closed')))}"
                    ),
                    seq=None,
                    stream="public:kline",
                    payload={
                        "symbol": sym,
                        "mark_price": float(event.get("close") or 0),
                        "interval": event.get("interval"),
                        "closed": bool(event.get("closed")),
                        "ts": event.get("ts") or time.time(),
                    },
                )
                # Candle close on selected pair → refresh detail for Analysis/place path
                if (
                    event.get("closed")
                    and event.get("interval") == self.settings.primary_timeframe
                ):
                    with self._lock:
                        selected = self.selected
                    if selected and sym == str(selected).upper():
                        try:
                            self._refresh_detail(sym, trigger="ws_kline_close")
                        except Exception as exc:  # noqa: BLE001
                            self.audit.log_action(
                                "ws_kline_close_refresh_error",
                                {"error": str(exc), "symbol": sym},
                            )
            elif et == "force_order":
                # Buffered inside BinanceFuturesWS; mark reliability stream alive
                self.ingest_ws_event(
                    event_id=(
                        f"force:{sym}:{event.get('event_time') or event.get('ts')}:"
                        f"{event.get('side')}:{event.get('qty')}"
                    ),
                    seq=None,
                    stream="public:forceOrder",
                    payload={
                        "symbol": sym,
                        "side": event.get("side"),
                        "qty": event.get("qty"),
                        "price": event.get("price"),
                        "ts": event.get("ts") or time.time(),
                        "source": "binance_forceOrder_ws",
                    },
                )
            elif et == "ws_connected":
                self.ws_reliability.connect(
                    stream=str(event.get("stream") or "binance:fstream"),
                    simulated=False,
                )
        except Exception as exc:  # noqa: BLE001
            self.audit.log_action("binance_ws_event_error", {"error": str(exc), "type": et})

    def _loop(self) -> None:
        # Immediate first scan, then resource-aware cadence
        while not self._stop.is_set():
            now = time.time()
            try:
                # Step 8.3 — heartbeat + automatic reconnection + health gate
                prev = self.ws_reliability.health()
                was_connected = bool(prev.get("connected"))
                ws_health = self.ws_reliability.tick()
                if was_connected and not ws_health.get("connected"):
                    self.recovery.on_websocket_disconnect()
                    self._ws_rest_reconcile(trigger="ws_heartbeat_timeout")
                    try:
                        self.run_position_recovery(trigger="websocket_disconnect")
                    except Exception as exc:  # noqa: BLE001
                        self.audit.log_action(
                            "ws_disconnect_recovery_error", {"error": str(exc)}
                        )
                elif (not was_connected) and ws_health.get("connected"):
                    self._on_ws_reconnected(trigger="automatic_reconnection")

                if self.policy.due(self._last_live_sync_ts, 45.0, now):
                    self.sync_live_account(force=False)
                    try:
                        self.sync_exchange_positions_orders(
                            force=False, cancel_orphans=True
                        )
                    except Exception as exc:  # noqa: BLE001
                        self.audit.log_action(
                            "exchange_pos_ord_sync_error", {"error": str(exc)}
                        )
                    self._last_live_sync_ts = now
                if self.policy.due(self._last_scan_ts, self.policy.scan_interval_sec, now):
                    self.refresh_scan(trigger="interval")
                    self._last_scan_ts = now
                elif self.policy.is_near_candle_close(now):
                    # Candle-close trigger: refresh selected detail only
                    with self._lock:
                        sym = self.selected
                    if sym:
                        self._refresh_detail(sym, trigger="candle_close")
                if self.policy.due(self._last_pos_ts, self.policy.position_mark_interval_sec, now):
                    fired = self.positions.check_exits()
                    self._last_pos_ts = now
                    for ev in fired:
                        self._record_exit_history(ev)
                        self.audit.log_action("position_exit", ev, symbol=ev.get("symbol"))
                        self.bus.publish("position_exit", ev)
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self.error = f"{type(exc).__name__}: {exc}"
                self.audit.log_action("loop_error", {"error": str(exc)})
            # Sleep short slices so candle-close window is catchable without busy loop
            self._stop.wait(2.0)

    def refresh_scan(
        self, trigger: str = "manual", *, mode: str = "full"
    ) -> dict[str, Any]:
        # Fast path for UI Scan button: ticker top-100 immediately, deepen in background
        if mode == "fast":
            seeded = self.seed_watchlist_from_ticker(trigger=f"fast:{trigger}")
            last = (seeded or {}).get("last_scan") or dict(self.last_scan or {})
            # If ticker seed failed, still try one full scan in-thread so UI is not empty
            if not (seeded or {}).get("ok") or not self.watchlist:
                return self.refresh_scan(trigger=f"fallback:{trigger}", mode="full")

            def _bg() -> None:
                # Wait briefly if another deep scan is mid-flight so Scan click
                # still refreshes scores instead of silently no-oping.
                got = self._deep_scan_lock.acquire(blocking=True, timeout=90.0)
                if not got:
                    self.audit.log_action(
                        "scan_bg_skipped_lock_timeout", {"trigger": trigger}
                    )
                    return
                try:
                    self.refresh_scan(trigger=f"bg:{trigger}", mode="full")
                finally:
                    self._deep_scan_lock.release()

            threading.Thread(target=_bg, name="afp-scan-deep", daemon=True).start()
            return last

        scanner = SelectiveScanner(
            self.client,
            universe_size=self.settings.scan_universe_size,
            watchlist_size=self.settings.watchlist_size,
            min_quote=self.settings.min_quote_volume_usdt,
            min_confirmations=self.settings.min_confirmations,
            timeframe=self.settings.primary_timeframe,
            market_data=self.market_data,
            decision=self.decision,
            futures_intel=self.futures_intel,
        )
        try:
            result = scanner.run()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.error = f"scan_failed:{type(exc).__name__}: {exc}"
                self.last_scan = {
                    "ts": time.time(),
                    "trigger": trigger,
                    "ok": False,
                    "error": str(exc),
                    "watchlist_size": len(self.watchlist or []),
                    "idle": True,
                }
            self.audit.log_action("scan_error", {"error": str(exc), "trigger": trigger})
            return dict(self.last_scan)
        # Never wipe a populated Market list on empty/idle scanner output
        if not (result.watchlist or []) and (self.watchlist or []):
            with self._lock:
                self.last_scan = {
                    "ts": time.time(),
                    "trigger": trigger,
                    "ok": False,
                    "error": (result.selection or {}).get("error") or "scan_empty_kept_prior",
                    "watchlist_size": len(self.watchlist or []),
                    "idle": True,
                    "kept_prior_watchlist": True,
                }
            self.audit.log_action(
                "scan_empty_kept_prior",
                {"trigger": trigger, "watchlist_size": len(self.watchlist or [])},
            )
            return dict(self.last_scan)
        # If scanner returned ticker-only soft rows, pad watchlist up to target from universe
        watch = list(result.watchlist or [])
        if len(watch) < self.settings.watchlist_size:
            try:
                uni = self.market_data.universe(
                    self.settings.scan_universe_size, self.settings.min_quote_volume_usdt
                )
            except Exception:  # noqa: BLE001
                uni = []
            have = {w.get("symbol") for w in watch}
            for row in uni:
                if len(watch) >= self.settings.watchlist_size:
                    break
                sym = row.get("symbol")
                if not sym or sym in have:
                    continue
                watch.append(
                    {
                        "symbol": sym,
                        "decision": "WAIT",
                        "score": 0.0,
                        "priority": float(row.get("quote_volume") or 0) / 1e9,
                        "last_close": float(row.get("last") or 0),
                        "quote_volume": row.get("quote_volume"),
                        "change_pct": row.get("change_pct"),
                        "should_trade": False,
                        "selected_for_trade": False,
                        "filter_passed": False,
                        "pass": "universe_pad",
                        "reasons": ["listed_from_ticker_universe"],
                    }
                )
                have.add(sym)
        with self._lock:
            # Keep prior Adaptive/EDE-confirmed candidates across light rescan so
            # UI does not flash score-only fakes for 2–3s then clear them.
            prior_confirmed = {
                str(c.get("symbol") or "").upper(): dict(c)
                for c in (self.trade_candidates or [])
                if c.get("should_trade")
                and not c.get("provisional_setup")
                and str(c.get("decision") or "").upper() in {"LONG", "SHORT"}
            }
            cleaned: list[dict[str, Any]] = []
            for row in watch:
                w = dict(row)
                sym_u = str(w.get("symbol") or "").upper()
                # Never trust scanner light should_trade as a live signal
                if w.get("provisional_setup") or str(w.get("pass") or "") != "deep_confirmed":
                    if not (
                        prior_confirmed.get(sym_u)
                        and prior_confirmed[sym_u].get("should_trade")
                    ):
                        w["should_trade"] = False
                        w["selected_for_trade"] = False
                        w["trade_ready"] = False
                # Re-attach prior deep confirmation onto matching symbols
                if sym_u in prior_confirmed:
                    prev = prior_confirmed[sym_u]
                    w["should_trade"] = True
                    w["selected_for_trade"] = True
                    w["provisional_setup"] = False
                    w["setup_score"] = prev.get("setup_score") or prev.get("score") or w.get(
                        "setup_score"
                    )
                    w["score"] = w.get("setup_score") or w.get("score")
                    w["decision"] = prev.get("decision") or w.get("decision")
                    w["pass"] = "deep_confirmed"
                cleaned.append(w)
            self.watchlist = self._sort_watchlist_by_score(cleaned)
            kept_cands = [
                prior_confirmed[str(w.get("symbol") or "").upper()]
                for w in self.watchlist
                if str(w.get("symbol") or "").upper() in prior_confirmed
            ]
            # Fresh scanner candidates are empty by design; keep confirmed only
            self.trade_candidates = kept_cands or []
            self.trade_candidates.sort(
                key=lambda r: -float(r.get("setup_score") or r.get("score") or 0)
            )
            sel = dict(result.selection or {})
            self.last_scan = {
                "ts": time.time(),
                "trigger": trigger,
                "ok": True,
                "phase": 5,
                "step": "5.1",
                "universe_size": result.universe_size,
                "eligible_pairs": result.eligible_pairs,
                "scanned": result.scanned,
                "light_analyzed": sel.get("light_analyzed", result.scanned),
                "deep_scanned": result.deep_scanned,
                "filtered_out": result.filtered_out,
                "filter_board": dict(result.filter_board or {}),
                "universe_source": sel.get("universe_source")
                or getattr(self.client, "last_universe_source", None),
                "watchlist_size": len(cleaned),
                "actionable": sum(
                    1 for w in cleaned if w.get("decision") in {"LONG", "SHORT"}
                ),
                "trade_candidates": [
                    c.get("symbol") for c in self.trade_candidates if c.get("symbol")
                ],
                "provisional_n": sum(1 for w in cleaned if w.get("provisional_setup")),
                "selection": sel,
                "idle": bool(sel.get("idle")),
                "refreshing": False,
                "seed_only": False,
                "schedule": {
                    "scan_interval_sec": self.policy.scan_interval_sec,
                    "mode": "candle_close_event_interval",
                },
                "rule": "crypto_top_n_no_fake_light_trade_signals",
            }
            self.error = None
            # Prefer best confirmed trade candidate; else top watchlist
            if self.trade_candidates:
                self.selected = self.trade_candidates[0]["symbol"]
            elif not self.selected and cleaned:
                self.selected = cleaned[0]["symbol"]
            selected = self.selected
            last = dict(self.last_scan)
        self.bus.publish("scan_complete", last)
        self.audit.log_action("scan", last)
        # Only deep-refresh detail when we have a real trade candidate (keeps Scan click fast)
        if selected and result.trade_candidates:
            try:
                self._refresh_detail(selected, trigger=f"scan:{trigger}")
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self.error = f"detail_refresh:{type(exc).__name__}: {exc}"
                self.audit.log_action(
                    "detail_refresh_error",
                    {"error": str(exc), "symbol": selected, "trigger": trigger},
                )
        # Auto signal → auto place when enabled (live or paper)
        try:
            self.maybe_auto_place_after_scan(trigger=trigger)
        except Exception as exc:  # noqa: BLE001
            self.audit.log_action("auto_place_error", {"error": str(exc), "trigger": trigger})
        return last

    def sync_exchange_positions_orders(
        self, *, force: bool = False, cancel_orphans: bool = True
    ) -> dict[str, Any]:
        """Exchange is source of truth for open positions + conditional orders.

        Fixes false Control Center flat (0 positions) while live ALGO/etc still open,
        and ghost local protective STOP rows after exchange SL fills.
        """
        now = time.time()
        cache = getattr(self, "_exchange_pos_ord_cache", None) or {}
        if (
            not force
            and cache.get("ok")
            and (now - float(cache.get("ts") or 0)) < 12.0
        ):
            return dict(cache)
        out: dict[str, Any] = {
            "ok": False,
            "ts": now,
            "positions": [],
            "orders": [],
            "orphans_cancelled": [],
            "source": "binance_position_risk_plus_algo",
        }
        if not self._live_orders_active() or self.private is None:
            with self._lock:
                out["ok"] = True
                out["skipped"] = True
                out["source"] = "paper_broker"
                out["positions"] = self.broker.open_positions_dicts()
                out["orders"] = self.broker.working_orders()
                self._exchange_pos_ord_cache = dict(out)
            return out

        lev = float(self.broker.leverage or self.settings.position_leverage or 5.0)
        positions: list[dict[str, Any]] = []
        open_syms: set[str] = set()
        try:
            risk = self.private.position_risk()
            for p in risk:
                amt = float(p.get("positionAmt") or 0)
                if abs(amt) <= 0:
                    continue
                sym = str(p.get("symbol") or "").upper()
                open_syms.add(sym)
                positions.append(
                    {
                        "id": f"exch-{sym}",
                        "symbol": sym,
                        "side": "LONG" if amt > 0 else "SHORT",
                        "status": "open",
                        "entry": float(p.get("entryPrice") or 0),
                        "qty": abs(amt),
                        "leverage": float(p.get("leverage") or lev),
                        "mark_price": float(p.get("markPrice") or 0) or None,
                        "unRealizedProfit": float(p.get("unRealizedProfit") or 0),
                        "stop": 0.0,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            out["error"] = f"position_risk:{exc}"
            self._exchange_pos_ord_cache = dict(out)
            return out

        # Build order list from exchange algo + regular open orders
        orders: list[dict[str, Any]] = []
        algo_by_sym: dict[str, list[dict[str, Any]]] = {}
        try:
            for row in self.private.open_algo_orders() or []:
                sym = str(row.get("symbol") or "").upper()
                if not sym:
                    continue
                algo_by_sym.setdefault(sym, []).append(row)
                orders.append(
                    {
                        "order_id": str(row.get("algoId") or row.get("clientAlgoId") or ""),
                        "client_order_id": row.get("clientAlgoId"),
                        "symbol": sym,
                        "side": row.get("side"),
                        "type": row.get("orderType") or row.get("type") or "ALGO",
                        "status": row.get("algoStatus") or row.get("status") or "NEW",
                        "price": float(
                            row.get("triggerPrice")
                            or row.get("stopPrice")
                            or row.get("price")
                            or 0
                        )
                        or None,
                        "qty": float(row.get("quantity") or row.get("origQty") or 0)
                        or None,
                        "reduce_only": bool(row.get("reduceOnly")),
                        "protective": str(row.get("orderType") or "")
                        .upper()
                        .startswith("STOP"),
                        "algo": True,
                        "source": "binance_openAlgoOrders",
                    }
                )
        except Exception as exc:  # noqa: BLE001
            out["algo_error"] = str(exc)
        try:
            for row in self.private.open_orders() or []:
                sym = str(row.get("symbol") or "").upper()
                orders.append(
                    {
                        "order_id": str(row.get("orderId") or ""),
                        "client_order_id": row.get("clientOrderId"),
                        "symbol": sym,
                        "side": row.get("side"),
                        "type": row.get("type"),
                        "status": row.get("status") or "NEW",
                        "price": float(
                            row.get("stopPrice") or row.get("price") or 0
                        )
                        or None,
                        "qty": float(row.get("origQty") or row.get("quantity") or 0)
                        or None,
                        "reduce_only": bool(row.get("reduceOnly")),
                        "protective": str(row.get("type") or "")
                        .upper()
                        .startswith("STOP"),
                        "source": "binance_openOrders",
                    }
                )
        except Exception as exc:  # noqa: BLE001
            out["orders_error"] = str(exc)

        orphans: list[dict[str, Any]] = []
        if cancel_orphans:
            # Any algo/open-order symbol with zero position → cancel leftover brackets
            orphan_syms = {
                str(o.get("symbol") or "").upper()
                for o in orders
                if o.get("symbol")
            } - open_syms
            for sym in sorted(orphan_syms):
                try:
                    cancel = self.private.cancel_all_algo_orders(sym)
                except Exception as exc:  # noqa: BLE001
                    cancel = {"ok": False, "error": str(exc)}
                orphans.append({"symbol": sym, "cancel_algo": cancel})
            if orphan_syms:
                # Drop cancelled symbols from the visible order list
                orders = [
                    o
                    for o in orders
                    if str(o.get("symbol") or "").upper() in open_syms
                ]

        # Broker memory must match exchange — never show ghost locals
        self.broker.replace_open_positions(positions)
        self.broker.replace_open_orders(orders)
        try:
            self.trade_history.reconcile_flat_exchange(open_syms)
        except Exception:  # noqa: BLE001
            pass

        out.update(
            {
                "ok": True,
                "positions": positions,
                "orders": orders,
                "position_count": len(positions),
                "order_count": len(orders),
                "open_symbols": sorted(open_syms),
                "orphans_cancelled": orphans,
            }
        )
        self._exchange_pos_ord_cache = dict(out)
        if orphans:
            self.audit.log_action(
                "orphan_protective_cancelled",
                {"orphans": orphans, "open_symbols": sorted(open_syms)},
            )
        return out

    def sync_live_account(self, *, force: bool = False) -> dict[str, Any]:
        """Pull real Binance USDT-M wallet into broker capital for Control Center."""
        now = time.time()
        cache = self._live_account_cache or {}
        if (
            not force
            and cache.get("ok")
            and (now - float(cache.get("ts") or 0)) < 20.0
        ):
            return dict(cache)
        out: dict[str, Any] = {
            "ok": False,
            "ts": now,
            "mode": "paper" if self.settings.paper_mode else "live",
            "configured": bool(getattr(self.private, "configured", False)),
        }
        if self.settings.paper_mode or not getattr(self.private, "configured", False):
            with self._lock:
                out["ok"] = True
                out["skipped"] = True
                out["available_balance"] = float(self.broker.available_margin())
                out["total_wallet_balance"] = float(self.broker.capital)
                out["source"] = "paper_broker"
                self._live_account_cache = dict(out)
            return out
        try:
            acct = self.private.account()
            avail = float(acct.get("availableBalance") or 0)
            total = float(
                acct.get("totalWalletBalance")
                or acct.get("totalMarginBalance")
                or avail
            )
            with self._lock:
                if total > 0:
                    self.broker.capital = total
                    self.risk.capital = total
                    # Keep daily-loss baseline in sync with live wallet (avoid
                    # start_equity=483 vs sizing capital=300 false daily_loss_gate)
                    if float(self.risk.start_equity) <= float(
                        self.settings.initial_capital_usdt
                    ) + 1e-6:
                        self.risk.start_equity = total
                    else:
                        self.risk.start_equity = max(
                            float(self.risk.start_equity), total
                        )
                out.update(
                    {
                        "ok": True,
                        "available_balance": avail,
                        "total_wallet_balance": total,
                        "unrealized_pnl": float(acct.get("totalUnrealizedProfit") or 0),
                        "source": "binance_fapi_v2_account",
                        "positions_open": sum(
                            1
                            for p in (acct.get("positions") or [])
                            if abs(float(p.get("positionAmt") or 0)) > 0
                        ),
                    }
                )
                self._live_account_cache = dict(out)
            return out
        except Exception as exc:  # noqa: BLE001
            out["error"] = str(exc)
            self._live_account_cache = dict(out)
            return out

    def _live_orders_active(self) -> bool:
        return (
            (not self.settings.paper_mode)
            and bool(self.settings.live_orders_enabled)
            and bool(self.launch.user_live_yes)
            and bool(getattr(self.private, "configured", False))
        )

    def _pretrade_exposure(self) -> tuple[int, float, float]:
        """Open count / used margin / leverage — prefer live exchange when armed."""
        leverage = float(self.broker.leverage)
        if self._live_orders_active():
            try:
                risk = self.private.position_risk() if self.private else []
                open_rows = [
                    p for p in risk if abs(float(p.get("positionAmt") or 0)) > 0
                ]
                used = 0.0
                for p in open_rows:
                    notional = abs(float(p.get("notional") or 0))
                    lev = float(p.get("leverage") or leverage or 1)
                    used += notional / max(lev, 1.0)
                    leverage = max(leverage, lev)
                return len(open_rows), used, leverage
            except Exception:  # noqa: BLE001
                pass
        used_margin = max(
            0.0,
            float(self.broker.capital) - float(self.broker.available_margin()),
        )
        return len(self.broker.open_positions_dicts()), used_margin, leverage

    def live_close_symbol(self, symbol: str, *, reason: str = "manual") -> dict[str, Any]:
        """Flatten a live USDT-M position: cancel algo brackets, then reduce-only MARKET."""
        sym = symbol.upper()
        if not self._live_orders_active() or self.private is None:
            return {
                "ok": False,
                "error": "live_orders_not_active",
                "symbol": sym,
                "assumed_success": False,
            }
        from ai_futures_pro.execution.safety import format_to_step

        try:
            rows = [
                p
                for p in self.private.position_risk()
                if str(p.get("symbol") or "").upper() == sym
                and abs(float(p.get("positionAmt") or 0)) > 0
            ]
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": f"position_risk_failed:{exc}",
                "symbol": sym,
                "assumed_success": False,
            }
        if not rows:
            # Still cancel leftover algo brackets when exchange is already flat
            try:
                cancel = self.private.cancel_all_algo_orders(sym)
            except Exception as exc:  # noqa: BLE001
                cancel = {"ok": False, "error": str(exc)}
            try:
                self.sync_exchange_positions_orders(force=True, cancel_orphans=True)
            except Exception:  # noqa: BLE001
                pass
            return {
                "ok": True,
                "skipped": True,
                "reason": "no_open_position",
                "symbol": sym,
                "cancel_algo": cancel,
            }
        amt = float(rows[0].get("positionAmt") or 0)
        qty = abs(amt)
        side = "SELL" if amt > 0 else "BUY"
        filt = self.execution.filters_for(sym, require_exchange=True)
        step = float(filt.get("market_step_size") or filt.get("step_size") or 1)
        qp = filt.get("quantity_precision")
        qty_str = format_to_step(
            qty, step, precision=int(qp) if qp is not None else None
        )
        cancel = self.private.cancel_all_algo_orders(sym)
        try:
            order = self.private.place_order(
                symbol=sym,
                side=side,
                type="MARKET",
                quantity=qty_str,
                reduceOnly="true",
                newOrderRespType="RESULT",
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": f"live_close_rejected:{exc}",
                "symbol": sym,
                "cancel_algo": cancel,
                "assumed_success": False,
            }
        result = {
            "ok": True,
            "symbol": sym,
            "reason": reason,
            "side": side,
            "qty": qty_str,
            "order_id": order.get("orderId"),
            "status": order.get("status"),
            "avg_price": order.get("avgPrice"),
            "executed_qty": order.get("executedQty"),
            "cancel_algo": cancel,
            "assumed_success": False,
            "confirmed": str(order.get("status") or "").upper()
            in {"FILLED", "PARTIALLY_FILLED"},
        }
        self.audit.log_action("live_close", result, symbol=sym)
        self.bus.publish("live_close", result)
        if result.get("confirmed"):
            # Prefer known realized; skip RCC count when only mark-to-market residual
            pnl_raw = rows[0].get("unRealizedProfit")
            try:
                pnl = float(pnl_raw) if pnl_raw is not None else None
            except (TypeError, ValueError):
                pnl = None
            self.risk_controls.record_trade_result(
                win=bool(pnl is not None and pnl >= 0),
                trade_key=f"live_close:{sym}:{result.get('order_id')}",
                realized_pnl=pnl,
                close_reason=str(reason or "live_close"),
            )
            try:
                self.sync_exchange_positions_orders(force=True, cancel_orphans=True)
            except Exception:  # noqa: BLE001
                pass
        return result

    def _controlled_live_pilot_active(self) -> bool:
        """True when user-armed controlled live pilot may place pullback setups."""
        try:
            stage = str((self.launch.snapshot() or {}).get("stage") or "")
        except Exception:  # noqa: BLE001
            stage = ""
        return bool(
            (
                self.settings.controlled_live_test_allowed
                or self.settings.user_live_yes
                or stage in {"live_pilot", "production"}
            )
            and self.settings.live_armed
            and not self.settings.paper_mode
            and self.settings.trading_enabled
        )

    def maybe_score_exit_open_positions(
        self, *, trigger: str = "scan"
    ) -> dict[str, Any]:
        """Score/signal-end exits are DISABLED.

        Entry still requires setup score ≥70 + pullback gates.
        Once a live position is open, hold until exchange SL/TP / protective
        stop / admin close — do NOT flatten when the board score fades or the
        signal flips. User rule: signal-time trade on ≠ signal-end trade off.
        """
        out = {
            "ok": True,
            "trigger": trigger,
            "skipped": True,
            "disabled": True,
            "reason": "score_signal_exit_disabled_hold_sl_tp",
            "rule": "entry_on_signal_exit_only_sl_tp_not_score_fade",
            "exits": [],
            "closed_n": 0,
            "min_hold_score": None,
        }
        self.audit.log_action("score_exit_scan", out)
        return out

    def maybe_auto_place_after_scan(self, *, trigger: str = "scan") -> dict[str, Any]:
        """Place every ≥70 trade-candidate (not only #1), up to RCC max open positions."""
        # Score-fade / signal-flip auto-flat is disabled (hold SL/TP only).
        try:
            self.maybe_score_exit_open_positions(trigger=trigger)
        except Exception as exc:  # noqa: BLE001
            self.audit.log_action(
                "score_exit_error", {"error": str(exc), "trigger": trigger}
            )
        if not bool(getattr(self.settings, "auto_trade", False)):
            result = {"ok": False, "skipped": True, "reason": "auto_trade_off"}
            self._last_auto_place = result
            return result
        if not self.settings.trading_enabled:
            result = {"ok": False, "skipped": True, "reason": "trading_disabled"}
            self._last_auto_place = result
            return result
        with self._lock:
            candidates = list(self.trade_candidates or [])
        if not candidates:
            # Fall back to watchlist rows marked should_trade
            with self._lock:
                candidates = [
                    w
                    for w in (self.watchlist or [])
                    if w.get("should_trade") or w.get("selected_for_trade")
                ]
        # IMPORTANT: do NOT return early when candidates is empty.
        # Light scan often leaves the board at 70–74 with should_trade=False
        # while deep analysis is already ≥70 + tradeable (FIGHT case). The
        # near-miss deep probe below must still run.

        from ai_futures_pro.scanner.rank import MIN_TRADE_SCORE

        # Already-open symbols (exchange truth when live)
        open_syms: set[str] = set()
        open_n = 0
        try:
            if self._live_orders_active() and self.private is not None:
                risk = self.private.position_risk()
                for p in risk:
                    if abs(float(p.get("positionAmt") or 0)) > 0:
                        sym0 = str(p.get("symbol") or "").upper()
                        if sym0:
                            open_syms.add(sym0)
                open_n = len(open_syms)
            else:
                for p in self.broker.open_positions_dicts():
                    sym0 = str(p.get("symbol") or "").upper()
                    if sym0:
                        open_syms.add(sym0)
                open_n = len(open_syms)
        except Exception:  # noqa: BLE001
            open_syms = {
                str(p.get("symbol") or "").upper()
                for p in self.broker.open_positions_dicts()
                if p.get("symbol")
            }
            open_n = len(open_syms)

        try:
            max_pos = int(
                self.risk_controls.limits.get("maximum_open_positions") or 3
            )
        except Exception:  # noqa: BLE001
            max_pos = 3
        max_pos = max(1, min(20, max_pos))

        attempts: list[dict[str, Any]] = []
        placed_ok = 0
        for cand in candidates:
            if open_n >= max_pos:
                attempts.append(
                    {
                        "ok": True,
                        "skipped": True,
                        "reason": "max_open_positions",
                        "symbol": cand.get("symbol"),
                        "open_n": open_n,
                        "limit": max_pos,
                    }
                )
                break
            sym = str(cand.get("symbol") or "").upper()
            if not sym:
                attempts.append({"ok": False, "error": "candidate_missing_symbol"})
                continue
            if sym in open_syms:
                attempts.append(
                    {
                        "ok": True,
                        "skipped": True,
                        "reason": "already_open",
                        "symbol": sym,
                    }
                )
                continue
            score = float(cand.get("score") or cand.get("setup_score") or 0)
            if score < MIN_TRADE_SCORE:
                attempts.append(
                    {
                        "ok": True,
                        "skipped": True,
                        "reason": f"score_below_{MIN_TRADE_SCORE}",
                        "symbol": sym,
                        "score": score,
                    }
                )
                continue
            try:
                self._refresh_detail(sym, trigger=f"auto_place:{trigger}")
            except Exception as exc:  # noqa: BLE001
                attempts.append(
                    {
                        "ok": False,
                        "error": f"detail_failed:{exc}",
                        "symbol": sym,
                        "score": score,
                    }
                )
                continue
            # Deep refresh is authority: only place when still tradeable with side.
            # Prevents light ≥70 candidates from hitting wait_only after demote.
            board_now = next(
                (
                    w
                    for w in (self.watchlist or [])
                    if str(w.get("symbol") or "").upper() == sym
                ),
                {},
            )
            deep_side = str(board_now.get("decision") or "").upper()
            deep_score = float(
                board_now.get("setup_score") or board_now.get("score") or score or 0
            )
            if (
                not board_now.get("should_trade")
                or deep_side not in {"LONG", "SHORT"}
                or deep_score < MIN_TRADE_SCORE
            ):
                attempts.append(
                    {
                        "ok": True,
                        "skipped": True,
                        "reason": "not_tradeable_after_deep_refresh",
                        "symbol": sym,
                        "score": deep_score,
                        "should_trade": bool(board_now.get("should_trade")),
                        "entry_reason": board_now.get("entry_reason")
                        or board_now.get("place_blocked_reason"),
                        "classification": board_now.get("classification"),
                        "note": "Need signal + pullback confirmation before place",
                    }
                )
                continue
            placed = self.paper_place_selected()
            row = {
                "ok": bool(placed.get("ok")),
                "symbol": sym,
                "score": deep_score or score,
                "place": {
                    "ok": placed.get("ok"),
                    "error": placed.get("error"),
                    "order_id": placed.get("order_id"),
                    "assumed_success": placed.get("assumed_success"),
                    "confirmed": placed.get("confirmed"),
                },
            }
            attempts.append(row)
            if placed.get("ok") and (
                placed.get("confirmed") or placed.get("mode") == "live" or self.settings.paper_mode
            ):
                placed_ok += 1
                open_syms.add(sym)
                open_n += 1
                # Keep broker/exchange exposure fresh before next candidate gate
                try:
                    self.sync_exchange_positions_orders(
                        force=True, cancel_orphans=False
                    )
                except Exception:  # noqa: BLE001
                    pass
            elif not placed.get("ok"):
                # Hard block (daily loss / RCC / launch) — stop burning the rest
                err = str(placed.get("error") or "")
                if err in {
                    "candle_entry_not_confirmed",
                    "mtf_macro_against_side",
                    "classification_not_tradeable",
                    "trade_block_filter",
                    "advanced_entry_not_ready",
                    "adaptive_entry_not_ready",
                    "entry_decision_engine_blocked",
                    "sweep_less_strategy_needs_validation_before_live",
                    "late_entry_blocked",
                    "dynamic_rr_not_met",
                    "market_regime_wait",
                }:
                    # Light board ≥70 without real candle confirm — demote and continue
                    try:
                        self._demote_candidate(sym, err)
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                if err in {
                    "production_launch_gate_blocked",
                    "risk_control_center_blocked",
                    "new_trades_blocked_during_recovery",
                    "websocket_unreliable_blocks_new_trades",
                    "daily_loss_gate",
                } or "daily_loss" in err:
                    break

        # If nothing placed, deep-probe near-miss board rows (≥70) — light scores
        # often sit 73 while deep is already ≥70 + entry ok (FIGHT case).
        if placed_ok == 0 and open_n < max_pos:
            from ai_futures_pro.scanner.rank import MIN_TRADE_SCORE as _MIN

            with self._lock:
                near = sorted(
                    [
                        w
                        for w in (self.watchlist or [])
                        if str(w.get("decision") or "").upper() in {"LONG", "SHORT"}
                        and float(w.get("setup_score") or w.get("score") or 0) >= 70.0
                        and str(w.get("symbol") or "").upper() not in open_syms
                        and str(w.get("place_blocked_reason") or "")
                        not in {
                            "candle_entry_not_confirmed",
                            "mtf_macro_against_side",
                        }
                    ],
                    key=lambda r: -float(r.get("setup_score") or r.get("score") or 0),
                )[:6]
            for w in near:
                if open_n >= max_pos:
                    break
                sym_n = str(w.get("symbol") or "").upper()
                if not sym_n or sym_n in open_syms:
                    continue
                try:
                    self._refresh_detail(sym_n, trigger=f"auto_place_near:{trigger}")
                except Exception as exc:  # noqa: BLE001
                    attempts.append(
                        {
                            "ok": False,
                            "error": f"near_detail_failed:{exc}",
                            "symbol": sym_n,
                        }
                    )
                    continue
                board = next(
                    (
                        x
                        for x in (self.watchlist or [])
                        if str(x.get("symbol") or "").upper() == sym_n
                    ),
                    {},
                )
                deep_score = float(
                    board.get("setup_score") or board.get("score") or 0
                )
                if not board.get("should_trade") or deep_score < _MIN:
                    # Surface candle / entry block so idle isn't a mystery
                    entry_reason = board.get("entry_reason") or board.get(
                        "place_blocked_reason"
                    )
                    detail = getattr(self, "detail", None) or {}
                    td = {}
                    if (
                        not entry_reason
                        and isinstance(detail, dict)
                        and str(detail.get("symbol") or "").upper() == sym_n
                    ):
                        td = detail.get("trade_decision") or {}
                        candle = (
                            td.get("candle_entry")
                            if isinstance(td, dict)
                            else None
                        )
                        if isinstance(candle, dict):
                            entry_reason = candle.get("reason") or candle.get(
                                "confirm"
                            )
                        if not entry_reason and isinstance(td, dict):
                            reasons = td.get("reasons") or []
                            if reasons:
                                entry_reason = str(reasons[0])
                    if deep_score >= _MIN and entry_reason:
                        try:
                            self._demote_candidate(
                                sym_n, str(entry_reason)[:120]
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    attempts.append(
                        {
                            "ok": True,
                            "skipped": True,
                            "reason": "near_miss_not_tradeable_after_deep",
                            "symbol": sym_n,
                            "score": deep_score,
                            "should_trade": bool(board.get("should_trade")),
                            "entry_reason": entry_reason,
                            "classification": board.get("classification"),
                        }
                    )
                    continue
                placed = self.paper_place_selected()
                attempts.append(
                    {
                        "ok": bool(placed.get("ok")),
                        "symbol": sym_n,
                        "score": deep_score,
                        "near_miss_probe": True,
                        "place": {
                            "ok": placed.get("ok"),
                            "error": placed.get("error"),
                            "order_id": placed.get("order_id"),
                            "assumed_success": placed.get("assumed_success"),
                            "confirmed": placed.get("confirmed"),
                        },
                    }
                )
                if placed.get("ok") and (
                    placed.get("confirmed")
                    or placed.get("mode") == "live"
                    or self.settings.paper_mode
                ):
                    placed_ok += 1
                    open_syms.add(sym_n)
                    open_n += 1
                elif not placed.get("ok"):
                    err = str(placed.get("error") or "")
                    if err in {
                        "candle_entry_not_confirmed",
                        "mtf_macro_against_side",
                        "classification_not_tradeable",
                        "trade_block_filter",
                        "advanced_entry_not_ready",
                        "adaptive_entry_not_ready",
                        "entry_decision_engine_blocked",
                        "sweep_less_strategy_needs_validation_before_live",
                        "late_entry_blocked",
                        "dynamic_rr_not_met",
                        "market_regime_wait",
                    }:
                        try:
                            self._demote_candidate(sym_n, err)
                        except Exception:  # noqa: BLE001
                            pass
                    elif err in {
                        "production_launch_gate_blocked",
                        "risk_control_center_blocked",
                        "new_trades_blocked_during_recovery",
                        "websocket_unreliable_blocks_new_trades",
                        "daily_loss_gate",
                    } or "daily_loss" in err:
                        break

        if placed_ok == 0 and not attempts:
            result = {
                "ok": True,
                "skipped": True,
                "reason": "no_trade_candidates",
                "idle": True,
                "trigger": trigger,
                "near_miss_probed": True,
            }
            self._last_auto_place = result
            self.audit.log_action("auto_place", result)
            self.bus.publish("auto_place", result)
            return result

        result = {
            "ok": placed_ok > 0 or all(a.get("skipped") for a in attempts),
            "trigger": trigger,
            "auto_trade": True,
            "rule": "place_all_ge70_candidates_up_to_max_open_positions",
            "candidate_count": len(candidates),
            "placed_ok": placed_ok,
            "open_before": len(open_syms) - placed_ok,
            "max_open_positions": max_pos,
            "attempts": attempts,
            # Back-compat single-symbol fields = first successful (or first attempt)
            "symbol": next(
                (a.get("symbol") for a in attempts if a.get("place", {}).get("ok")),
                (attempts[0].get("symbol") if attempts else None),
            ),
            "place": next(
                (a.get("place") for a in attempts if a.get("place")),
                None,
            ),
        }
        self._last_auto_place = result
        self.audit.log_action("auto_place", result)
        self.bus.publish("auto_place", result)
        return result

    def _refresh_detail(self, symbol: str, trigger: str = "select") -> None:
        raw = self.market_data.klines(symbol, self.settings.primary_timeframe, 120)
        candle_source = (
            self.market_data.klines_source(symbol, self.settings.primary_timeframe, 120)
            or getattr(self.client, "last_klines_source", None)
            or "unknown"
        )
        if not raw or len(raw) < 30:
            with self._lock:
                self.error = f"klines_unavailable:{symbol}"
                # Keep prior detail if same symbol; else surface wait state
                if not self.detail or (self.detail.get("report") or {}).get("symbol") != symbol:
                    self.detail = {
                        "report": {
                            "symbol": symbol,
                            "decision": "WAIT",
                            "should_trade": False,
                            "reasons": ["klines_unavailable_or_rate_limited"],
                            "signal_cancelled": True,
                            "candle_source": candle_source,
                        },
                        "plan": None,
                        "risk": None,
                        "layers_present": False,
                        "trade_decision": {"should_trade": False},
                    }
                    self.klines = []
                    self.selected = symbol
            return
        series = self.candles.parse(symbol, self.settings.primary_timeframe, raw)
        # Skip duplicate work if still on same closed candle (unless manual select)
        open_t = series.last_close_time_ms()
        if (
            trigger.startswith("candle_close")
            and open_t is not None
            and open_t == self._last_detail_candle_open
        ):
            return
        # Parallel: futures intel + HTF/MTF klines (serial multi-TF was the slow path)
        from concurrent.futures import ThreadPoolExecutor, as_completed

        htf_tf = HTF_MAP.get(self.settings.primary_timeframe, "1h")
        mtf_tfs = [
            row["tf"]
            for row in MTF_HIERARCHY
            if row["tf"]
            not in {self.settings.primary_timeframe, htf_tf}
        ]

        def _intel():
            return self.futures_intel.snapshot(symbol)

        def _kl(tf: str):
            return tf, self.market_data.klines(
                symbol, tf, MTF_LIMITS.get(tf, 120)
            )

        def _spot_trades():
            client = getattr(self.market_data, "client", None)
            if client is None or not hasattr(client, "spot_agg_trades"):
                return []
            try:
                return client.spot_agg_trades(symbol, limit=1000)
            except Exception:  # noqa: BLE001
                return []

        intel: dict[str, Any] = {}
        htf_raw: list = []
        raw_by_tf: dict[str, list] = {}
        spot_trades: list = []
        with ThreadPoolExecutor(max_workers=7) as pool:
            futs = {
                pool.submit(_intel): "intel",
                pool.submit(_kl, htf_tf): "htf",
                pool.submit(_spot_trades): "spot_trades",
            }
            for tf in mtf_tfs:
                futs[pool.submit(_kl, tf)] = f"mtf:{tf}"
            for fut in as_completed(futs):
                label = futs[fut]
                try:
                    val = fut.result()
                except Exception:  # noqa: BLE001
                    continue
                if label == "intel":
                    intel = val if isinstance(val, dict) else {}
                elif label == "htf":
                    _tf, htf_raw = val
                elif label == "spot_trades":
                    spot_trades = val if isinstance(val, list) else []
                elif label.startswith("mtf:"):
                    tf_name, raw_tf = val
                    raw_by_tf[tf_name] = raw_tf or []

        from ai_futures_pro.order_flow.spot_trade_freq import (
            analyze_spot_trade_frequency,
        )

        spot_trade_freq = analyze_spot_trade_frequency(
            spot_trades, symbol=symbol
        )

        htf_series = self.candles.parse(symbol, htf_tf, htf_raw or [])
        mtf_series: dict[str, Any] = {
            self.settings.primary_timeframe: series,
            htf_tf: htf_series,
        }
        for tf_name, raw_tf in raw_by_tf.items():
            try:
                mtf_series[tf_name] = self.candles.parse(symbol, tf_name, raw_tf)
            except Exception:  # noqa: BLE001
                continue
        report = self.decision.evaluate(
            series,
            futures_intel=intel,
            htf_series=htf_series,
            mtf_series=mtf_series,
            spot_trade_freq=spot_trade_freq,
        )
        report["candle_source"] = candle_source
        atr = float(
            (report.get("layers") or {}).get("technical", {}).get("atr")
            or (report.get("volatility") or {}).get("atr")
            or report.get("last_close", 0) * 0.01
        )
        plan = None
        risk = None
        multi_entry = None
        next_entry = None
        multi_tp = None
        stop_mgmt = None
        if report.get("decision") in {"LONG", "SHORT"}:
            # Provisional plan; rebuilt after Adaptive Entry selects family SL/TP
            plan_obj = build_scaled_plan(report["decision"], float(report["last_close"]), atr)
            plan = plan_obj.to_dict()
            plan, drr0 = apply_dynamic_rr_to_plan(
                plan,
                entry=float(report["last_close"]),
                report=report,
                atr=atr,
            )
            report["dynamic_rr"] = drr0
            risk = self.risk.evaluate_plan(
                report["decision"],
                float(report["last_close"]),
                plan["stop_loss"],
                plan["take_profits"],
                risk_class=report.get("risk_class"),
                risk_size_mult=float(report.get("risk_size_mult") or 1.0),
                report=report,
                dynamic_rr=drr0,
                atr=atr,
            )
            # Step 6.2 — multi-entry with remaining-risk recalc (fills not guaranteed)
            multi_entry = self.multi_entry.from_scaled_plan(
                plan,
                capital=float(self.broker.capital or self.settings.initial_capital_usdt),
                risk_per_trade_pct=self.settings.risk_per_trade_pct,
                risk_size_mult=float(report.get("risk_size_mult") or 1.0),
                symbol=symbol,
            )
            next_entry = self.multi_entry.size_next_entry(multi_entry)
            if next_entry.get("ok"):
                multi_entry = next_entry.get("plan") or multi_entry
            # Step 6.3 — multi-TP plan preview (qty from next-entry sizing when available)
            preview_qty = float((next_entry or {}).get("qty") or 0.0)
            if preview_qty <= 0 and risk:
                preview_qty = float((risk.get("sizing") or {}).get("qty") or 0.0)
            multi_tp = self.multi_tp.from_scaled_plan(
                plan,
                quantity=preview_qty or 1.0,
                entry=float(report["last_close"]),
                symbol=symbol,
            )
            # Step 6.4 — stop management plan (structural + ATR validate + sync)
            stop_mgmt = self.stop_loss_mgr.from_scaled_plan(
                plan,
                entry=float(report["last_close"]),
                atr=atr,
                quantity=preview_qty or 1.0,
                symbol=symbol,
            )
        # Step 5.3 — refresh trade decision with plan/risk for RR + invalidation
        from ai_futures_pro.decision.trade_decision import build_trade_decision

        # Closed-candle stamps for Advanced Entry step 4 (15M + 5M)
        report = dict(report)
        report["analysis_on_closed_bars"] = True
        report["primary_candle_closed"] = bool(getattr(series, "closed", True)) or True
        m5s = mtf_series.get("5m") or mtf_series.get("5M")
        if m5s is not None:
            report["entry_candle_closed"] = bool(getattr(m5s, "closed", False)) or (
                self.candles.closed_bars(m5s).closed
            )
            if getattr(m5s, "open_times", None):
                report["entry_open_time"] = m5s.open_times[-1]
        else:
            report["entry_candle_closed"] = bool(report.get("entry_candle_closed"))
        if getattr(series, "open_times", None):
            report["primary_open_time"] = series.open_times[-1]

        live_mode = bool(
            self.settings.live_armed
            and not self.settings.paper_mode
            and self.settings.trading_enabled
        )
        report["_live_mode"] = live_mode
        report["_paper_mode"] = bool(self.settings.paper_mode) or not live_mode
        # Must reach Adaptive/EDE during analyze — otherwise live sweep-less
        # blocks wipe SHORT/LONG to WAIT before controlled pilot can authorize.
        report["_controlled_live_pilot"] = self._controlled_live_pilot_active()
        report["strategy_validation"] = self.strategies.validation_map()
        report["_missed_entry_tracker"] = self.missed_entries
        trade_decision = build_trade_decision(report, plan=plan, risk=risk)
        report["trade_decision"] = trade_decision
        report["advanced_entry"] = trade_decision.get("advanced_entry")
        report["adaptive_entry"] = trade_decision.get("adaptive_entry")
        report["late_entry"] = trade_decision.get("late_entry")
        report["market_regime"] = trade_decision.get("market_regime")
        report["regime"] = trade_decision.get("regime")
        report["regime_action"] = trade_decision.get("regime_action")
        report["strategy_family"] = trade_decision.get("strategy_family")
        report["sl_tp_profile"] = trade_decision.get("sl_tp_profile")
        # Upgrade 4 — per-coin regime risk multiplier (High Vol → reduce)
        regime_mult = trade_decision.get("risk_size_mult")
        if regime_mult is None and isinstance(trade_decision.get("market_regime"), dict):
            regime_mult = (trade_decision.get("market_regime") or {}).get(
                "risk_size_mult"
            )
        if regime_mult is not None:
            base_mult = float(report.get("risk_size_mult") or 1.0)
            report["risk_size_mult"] = min(base_mult, float(regime_mult))
            report["regime_risk_size_mult"] = float(regime_mult)
        report["setup_score"] = trade_decision.get("setup_score")
        report["classification"] = trade_decision.get("classification")
        report["classification_label"] = trade_decision.get("classification_label")
        report["market_trend"] = trade_decision.get("market_trend")
        report["entry_confirmation"] = trade_decision.get("entry_confirmation")
        report["risk_reward"] = trade_decision.get("risk_reward")
        report["invalidation"] = trade_decision.get("invalidation")
        report["should_trade"] = trade_decision.get("should_trade")
        report["candle_source"] = candle_source
        # Rebuild SL/TP with Adaptive family profile (own rules per strategy)
        fam = trade_decision.get("strategy_family") or (
            (trade_decision.get("adaptive_entry") or {}).get("family")
        )
        sl_prof = trade_decision.get("sl_tp_profile")
        if (
            fam
            and report.get("decision") in {"LONG", "SHORT"}
            and float(report.get("last_close") or 0) > 0
            and atr > 0
        ):
            plan_obj = build_scaled_plan(
                str(report["decision"]),
                float(report["last_close"]),
                atr,
                strategy_family=str(fam),
                sl_tp_profile=sl_prof if isinstance(sl_prof, dict) else None,
            )
            plan = plan_obj.to_dict()
            plan, drr = apply_dynamic_rr_to_plan(
                plan,
                entry=float(report["last_close"]),
                report=report,
                atr=atr,
            )
            report["dynamic_rr"] = drr
            risk = self.risk.evaluate_plan(
                str(report["decision"]),
                float(report["last_close"]),
                plan["stop_loss"],
                plan["take_profits"],
                risk_class=report.get("risk_class"),
                risk_size_mult=float(report.get("risk_size_mult") or 1.0),
                report=report,
                dynamic_rr=drr,
                atr=atr,
            )
        if candle_source and candle_source != "fapi":
            report["candle_source_note"] = (
                "Futures REST banned/limited — candles from free spot/data-api fallback "
                "(TA only; futures intel may still be incomplete)"
            )
            # Spot candles are for Analysis display; never treat as guaranteed futures fill path
            reasons = list(report.get("reasons") or [])
            if "candle_source_spot_fallback" not in reasons:
                reasons.append("candle_source_spot_fallback")
            report["reasons"] = reasons
        # Step 7.4 — strategy match / enable gate (admin can disable strategies)
        strategy_match = self.strategies.match_report(report)
        report["strategy_match"] = strategy_match
        report["matched_strategies"] = strategy_match.get("matched")
        if strategy_match.get("blocked_by_disabled_strategies"):
            report["should_trade"] = False
            if isinstance(report.get("trade_decision"), dict):
                report["trade_decision"] = dict(report["trade_decision"])
                report["trade_decision"]["should_trade"] = False
                report["trade_decision"]["strategy_blocked"] = True
                report["trade_decision"]["strategy_match"] = strategy_match
        # Entry Decision Engine — new authority (not indicator-threshold tweaks)
        from ai_futures_pro.decision.entry_decision_engine import run_entry_decision_engine

        live_mode = bool(
            self.settings.live_armed
            and not self.settings.paper_mode
            and self.settings.trading_enabled
        )
        # Prefer preserved signal side — never feed a false WAIT into EDE when
        # candle/adaptive already confirmed SHORT/LONG (was causing decision_wait).
        td_pre = report.get("trade_decision") if isinstance(report.get("trade_decision"), dict) else {}
        ede_side = str(
            td_pre.get("signal_side")
            or td_pre.get("decision")
            or report.get("signal_side")
            or report.get("decision")
            or "WAIT"
        ).upper()
        if ede_side not in {"LONG", "SHORT"}:
            candle_pre = td_pre.get("candle_entry") if isinstance(td_pre.get("candle_entry"), dict) else {}
            reason = str(candle_pre.get("reason") or "").lower()
            if "short" in reason:
                ede_side = "SHORT"
            elif "long" in reason:
                ede_side = "LONG"
        ede = run_entry_decision_engine(
            report,
            decision=ede_side,
            candle=(report.get("trade_decision") or {}).get("candle_entry"),
            advanced=report.get("advanced_entry")
            or (report.get("trade_decision") or {}).get("advanced_entry"),
            strategy_match=strategy_match,
            strategy_validation=self.strategies.validation_map(),
            paper_mode=bool(self.settings.paper_mode) or not live_mode,
            live_mode=live_mode,
            controlled_live_pilot=self._controlled_live_pilot_active(),
        )
        report["entry_decision_engine"] = ede
        if isinstance(report.get("trade_decision"), dict):
            report["trade_decision"] = dict(report["trade_decision"])
            report["trade_decision"]["entry_decision_engine"] = ede
            # Keep directional signal on the board even when place is blocked
            if ede_side in {"LONG", "SHORT"}:
                report["trade_decision"]["signal_side"] = ede_side
                if report["trade_decision"].get("decision") == "WAIT":
                    report["trade_decision"]["decision"] = ede_side
                    out_keep = report["trade_decision"].get("output")
                    if isinstance(out_keep, dict):
                        out_keep = dict(out_keep)
                        out_keep["decision"] = ede_side
                        report["trade_decision"]["output"] = out_keep
                report["decision"] = ede_side
        if not ede.get("ok"):
            report["should_trade"] = False
            if isinstance(report.get("trade_decision"), dict):
                report["trade_decision"]["should_trade"] = False
                # Do NOT wipe SHORT/LONG → WAIT here — that caused Gate Intelligence
                # Final Decision "decision_wait" while every other gate showed PASS.
                reasons = list(report["trade_decision"].get("reasons") or [])
                reasons = (
                    [f"Entry Decision Engine: {ede.get('primary')}"] + reasons
                )[:8]
                report["trade_decision"]["reasons"] = reasons
                out = report["trade_decision"].get("output")
                if isinstance(out, dict):
                    out = dict(out)
                    out["reasons"] = reasons
                    report["trade_decision"]["output"] = out
        elif ede.get("ok") and ede_side in {"LONG", "SHORT"}:
            # EDE authorized (incl. controlled live pilot) — promote place when
            # Adaptive + candle pullback/confirm already ready at ≥70.
            adaptive_now = report.get("adaptive_entry") or {}
            adaptive_ok = bool(adaptive_now.get("ok")) or bool(
                adaptive_now.get("controlled_live_pilot_authorized")
            )
            td_now = report.get("trade_decision") or {}
            if adaptive_ok and isinstance(td_now, dict):
                score_now = float(
                    td_now.get("setup_score") or report.get("setup_score") or 0
                )
                candle_now = td_now.get("candle_entry") or {}
                cg = candle_now.get("gates") if isinstance(candle_now.get("gates"), dict) else {}
                if (
                    score_now >= 70.0
                    and bool(candle_now.get("ok"))
                    and bool(cg.get("pullback_zone"))
                    and bool(cg.get("candle_confirm"))
                ):
                    report["should_trade"] = True
                    report["trade_decision"]["should_trade"] = True
                    report["trade_decision"]["decision"] = ede_side
                    report["decision"] = ede_side
        # Upgrade 6 — refresh Gate Intelligence after EDE authority
        if isinstance(report.get("trade_decision"), dict):
            from ai_futures_pro.decision.gate_intelligence import build_gate_intelligence

            gi = build_gate_intelligence(
                report["trade_decision"],
                report=report,
                ede=ede,
            )
            report["trade_decision"]["gate_intelligence"] = gi
            report["gate_intelligence"] = gi
            try:
                self.gate_intelligence.record_evaluation(
                    gi,
                    placed=bool(report.get("should_trade")),
                )
            except Exception:
                pass
        # Prefer live open-position Step 6.x state when signal refresh is WAIT/empty
        open_pos = None
        try:
            for p in self.broker.positions:
                if getattr(p, "status", None) != "open":
                    continue
                if str(getattr(p, "symbol", "") or "").upper() == symbol.upper():
                    open_pos = p
                    break
        except Exception:  # noqa: BLE001
            open_pos = None
        if open_pos is not None:
            if multi_tp is None and getattr(open_pos, "multi_tp", None):
                multi_tp = dict(open_pos.multi_tp)
            if stop_mgmt is None and getattr(open_pos, "stop_mgmt", None):
                stop_mgmt = dict(open_pos.stop_mgmt)
            # Keep prior sizing/multi-entry for Analysis while managing open trade
            with self._lock:
                prior = (
                    self.detail
                    if str(self.selected or "").upper() == symbol.upper()
                    else None
                )
            if prior and isinstance(prior, dict):
                if multi_entry is None and prior.get("multi_entry"):
                    multi_entry = prior.get("multi_entry")
                if next_entry is None and prior.get("next_entry"):
                    next_entry = prior.get("next_entry")
                if risk is None and prior.get("risk"):
                    risk = prior.get("risk")
                if plan is None and prior.get("plan"):
                    plan = prior.get("plan")
        detail = {
            "report": report,
            "plan": plan,
            "risk": risk,
            "position_sizing": (risk or {}).get("sizing") if risk else None,
            "multi_entry": multi_entry,
            "next_entry": next_entry,
            "multi_tp": multi_tp,
            "stop_mgmt": stop_mgmt,
            "execution_safety": {
                "step": "6.5",
                "engine": self.execution_safety.name,
                "checks": list(SAFETY_CHECKS),
                "confirmation_required": True,
                "assumed_success": False,
                "confirmed": None,
                "preflight_ok": None,
                "rule": "preflight_all_checks_then_await_exchange_confirmation",
                "note": "Step 6.5 · Preflight gated until place · free Binance confirm only",
            },
            "trade_decision": trade_decision.get("output") or trade_decision,
            "strategy_match": strategy_match,
            "engine": report.get("engine"),
            "trigger": trigger,
            "legacy": False,
            "layers_present": list((report.get("layers") or {}).keys()),
            "refreshed_at": time.time(),
        }
        with self._lock:
            self.selected = symbol
            self.klines = self.candles.to_klines(series)
            self.detail = detail
            self._last_detail_candle_open = open_t
        # Deep score / entry must update the scan board (light scores alone
        # were leaving FIGHT-like ≥70 setups off trade_candidates).
        try:
            self._sync_board_from_report(symbol, report)
        except Exception:  # noqa: BLE001
            pass
        self.audit.log_decision(report)
        self.bus.publish("detail_refresh", {"symbol": symbol, "trigger": trigger})

    def _sync_board_from_report(self, symbol: str, report: dict[str, Any]) -> None:
        """Push deep analysis score/should_trade onto watchlist + candidates."""
        from ai_futures_pro.scanner.rank import MIN_TRADE_SCORE

        sym_u = str(symbol or "").upper()
        if not sym_u or not isinstance(report, dict):
            return
        score = float(
            report.get("setup_score")
            or report.get("score")
            or ((report.get("ai_score") or {}).get("total") if isinstance(report.get("ai_score"), dict) else 0)
            or 0
        )
        td = report.get("trade_decision") or {}
        if not isinstance(td, dict):
            td = {}
        decision = str(
            td.get("signal_side")
            or td.get("decision")
            or report.get("signal_side")
            or report.get("decision")
            or "WAIT"
        ).upper()
        should = bool(
            report.get("should_trade")
            or td.get("should_trade")
        )
        tradeable = (
            should
            and score >= MIN_TRADE_SCORE
            and decision in {"LONG", "SHORT"}
        )
        candle = td.get("candle_entry") if isinstance(td.get("candle_entry"), dict) else {}
        # Hard rule: signal alone is not enough — need pullback + candle confirm.
        cg = candle.get("gates") if isinstance(candle.get("gates"), dict) else {}
        if cg:
            tradeable = tradeable and bool(
                cg.get("pullback_zone") and cg.get("candle_confirm")
            )
        elif candle:
            tradeable = tradeable and bool(candle.get("ok"))
        adaptive = (
            td.get("adaptive_entry")
            if isinstance(td.get("adaptive_entry"), dict)
            else report.get("adaptive_entry")
            if isinstance(report.get("adaptive_entry"), dict)
            else {}
        )
        if adaptive and adaptive.get("engine") == "adaptive_entry_engine_v1":
            tradeable = tradeable and (
                bool(adaptive.get("ok"))
                or bool(adaptive.get("controlled_live_pilot_authorized"))
            )
        ede = (
            td.get("entry_decision_engine")
            if isinstance(td.get("entry_decision_engine"), dict)
            else report.get("entry_decision_engine")
            if isinstance(report.get("entry_decision_engine"), dict)
            else {}
        )
        if ede and ede.get("engine") == "entry_decision_engine_v1":
            tradeable = tradeable and (
                bool(ede.get("ok"))
                or bool(ede.get("controlled_live_pilot_authorized"))
            )
        entry_reason = None
        if candle:
            entry_reason = candle.get("reason") or candle.get("confirm")
        if not entry_reason:
            reasons = td.get("reasons") or report.get("reasons") or []
            if reasons:
                entry_reason = str(reasons[0])
        class_label = (
            td.get("classification_label")
            or report.get("classification_label")
            or td.get("classification")
            or report.get("classification")
        )
        with self._lock:
            updated = False
            for w in self.watchlist or []:
                if str(w.get("symbol") or "").upper() != sym_u:
                    continue
                w["setup_score"] = score
                w["score"] = score
                w["decision"] = decision
                w["should_trade"] = tradeable
                w["selected_for_trade"] = tradeable
                w["provisional_setup"] = bool(
                    score >= MIN_TRADE_SCORE
                    and decision in {"LONG", "SHORT"}
                    and not tradeable
                )
                if tradeable:
                    w["pass"] = "deep_confirmed"
                if class_label:
                    w["classification"] = class_label
                if entry_reason:
                    w["entry_reason"] = str(entry_reason)[:160]
                    if not tradeable and score >= MIN_TRADE_SCORE:
                        w["place_blocked_reason"] = str(entry_reason)[:120]
                    elif tradeable:
                        w.pop("place_blocked_reason", None)
                updated = True
                break
            if not updated and tradeable:
                self.watchlist = list(self.watchlist or []) + [
                    {
                        "symbol": sym_u,
                        "decision": decision,
                        "setup_score": score,
                        "score": score,
                        "should_trade": True,
                        "selected_for_trade": True,
                        "provisional_setup": False,
                        "pass": "deep_confirmed",
                    }
                ]
            # Rebuild candidates from board truth — never provisional light rows
            self.trade_candidates = [
                dict(w)
                for w in (self.watchlist or [])
                if w.get("should_trade")
                and not w.get("provisional_setup")
                and str(w.get("decision") or "").upper() in {"LONG", "SHORT"}
                and float(w.get("setup_score") or w.get("score") or 0) >= MIN_TRADE_SCORE
            ]
            self.trade_candidates.sort(
                key=lambda r: -float(r.get("setup_score") or r.get("score") or 0)
            )
            self.watchlist = self._sort_watchlist_by_score(self.watchlist or [])

    def _demote_candidate(self, symbol: str, reason: str) -> None:
        """Drop a board candidate that failed a hard place gate (candle/macro)."""
        sym_u = str(symbol or "").upper()
        with self._lock:
            for w in self.watchlist or []:
                if str(w.get("symbol") or "").upper() != sym_u:
                    continue
                w["should_trade"] = False
                w["selected_for_trade"] = False
                w["place_blocked_reason"] = reason
                break
            self.trade_candidates = [
                c
                for c in (self.trade_candidates or [])
                if str(c.get("symbol") or "").upper() != sym_u
            ]

    def select(self, symbol: str) -> None:
        sym = symbol.upper()
        try:
            self.binance_ws.set_symbols(
                [sym, "BTCUSDT"] if sym != "BTCUSDT" else ["BTCUSDT"]
            )
        except Exception:  # noqa: BLE001
            pass
        self._refresh_detail(sym, trigger="select")

    def run_position_recovery(self, trigger: str = "manual") -> dict[str, Any]:
        """Step 6.6 — reload exchange positions/orders; block new trades until safe."""
        # Paper stand-in for exchange: persisted DB positions + broker open orders.
        # Live Phase 8 will swap these loaders for signed REST positionRisk / openOrders.
        exchange_positions = self.store.list_open_positions()
        # If memory still has positions (hot reload / disconnect) prefer union by id
        mem = {p["id"]: p for p in self.broker.open_positions_dicts()}
        for row in exchange_positions:
            mem[str(row.get("id"))] = row
        exchange_positions = list(mem.values())
        exchange_orders = list(self.broker.working_orders())
        local_before = self.broker.open_positions_dicts()

        def _apply_positions(rows: list[dict[str, Any]]) -> None:
            self.broker.replace_open_positions(rows)
            for r in rows:
                self.store.upsert_position(
                    str(r["id"]),
                    str(r.get("symbol") or ""),
                    str(r.get("side") or ""),
                    "open",
                    r,
                )

        def _apply_orders(orders: list[dict[str, Any]]) -> None:
            self.broker.replace_open_orders(orders)

        def _ensure_protective(miss: dict[str, Any]) -> dict[str, Any]:
            """Re-attach logical protective stop (no invented fill)."""
            pid = str(miss.get("position_id") or "")
            sym = str(miss.get("symbol") or "")
            stop = float(miss.get("expected_stop") or 0)
            qty = float(miss.get("qty") or 0)
            if stop <= 0 or qty <= 0:
                return {
                    "ok": False,
                    "error": "missing_stop_or_qty",
                    "position_id": pid,
                }
            synced = self.stop_loss_mgr.sync.sync_stop_order(
                pid,
                stop_price=stop,
                quantity=qty,
                reason="recovery_missing_protective",
            )
            order = synced.get("order") or {}
            protective = {
                "order_id": order.get("order_id"),
                "client_order_id": f"prot-{pid}",
                "symbol": sym,
                "side": "SELL" if str(miss.get("side")).upper() == "LONG" else "BUY",
                "type": "STOP_MARKET",
                "status": "NEW",
                "price": stop,
                "qty": qty,
                "reduce_only": True,
                "protective": True,
            }
            # Merge into working orders without duplicating
            existing = [
                o
                for o in self.broker.working_orders()
                if o.get("order_id") != protective["order_id"]
            ]
            existing.append(protective)
            self.broker.replace_open_orders(existing)
            # Update in-memory position stop_mgmt
            for p in self.broker.positions:
                if p.id == pid and p.status == "open":
                    sm = dict(p.stop_mgmt or {})
                    sm["protective_order"] = order
                    sm["effective_stop"] = stop
                    p.stop_mgmt = sm
                    p.stop = stop
                    break
            dup = self.recovery.register_client_order_id(protective["client_order_id"])
            return {
                "ok": True,
                "action": "restored_protective_order",
                "position_id": pid,
                "order": protective,
                "sync": synced,
                "client_order_id_registered": dup.get("ok"),
            }

        report = self.recovery.recover(
            trigger=trigger,
            exchange_positions=exchange_positions,
            exchange_orders=exchange_orders,
            local_positions=local_before,
            local_orders=exchange_orders,
            apply_positions=_apply_positions,
            apply_orders=_apply_orders,
            ensure_protective=_ensure_protective,
        )
        # Rebind stop sync qty for recovered positions
        for p in self.broker.positions:
            if p.status != "open":
                continue
            self.stop_loss_mgr.sync.register_position(
                p.id,
                quantity=p.qty,
                stop_order_id=((p.stop_mgmt or {}).get("protective_order") or {}).get(
                    "order_id"
                ),
            )
        with self._lock:
            self.last_recovery = report
            if self.detail is not None:
                self.detail["position_recovery"] = {
                    "step": "6.6",
                    "ready": report.get("ready"),
                    "trigger": trigger,
                    "missing_protective": len(report.get("missing_protective_orders") or []),
                    "trade_gate": report.get("trade_gate"),
                }
        self.audit.log_action("position_recovery", report)
        self.bus.publish("position_recovery", {"trigger": trigger, "ready": report.get("ready")})
        return report

    def notify_websocket_disconnect(self) -> dict[str, Any]:
        ws = self.ws_reliability.disconnect(reason="admin_or_feed_loss")
        ev = self.recovery.on_websocket_disconnect()
        self.audit.log_action(
            "websocket_disconnect",
            {"recovery": ev, "ws_reliability": ws},
        )
        reconcile = self._ws_rest_reconcile(trigger="websocket_disconnect")
        # Immediately re-sync positions — never trade on stale WS cache
        recovery = self.run_position_recovery(trigger="websocket_disconnect")
        return {
            "ok": True,
            "step": "8.3",
            "ws_reliability": self.ws_reliability.health(),
            "reconcile": reconcile,
            "position_recovery": recovery,
            "rule": "no_new_trades_on_stale_ws_price_or_position_data",
        }

    def _ws_rest_reconcile(self, *, trigger: str) -> dict[str, Any]:
        """REST snapshot reconciliation + account state recovery."""
        with self._lock:
            positions = self.broker.open_positions_dicts()
            orders = self.broker.working_orders()
            account = {
                "capital": float(self.broker.capital),
                "available_margin": float(self.broker.available_margin()),
                "used_margin": max(
                    0.0,
                    float(self.broker.capital) - float(self.broker.available_margin()),
                ),
                "wallet_balance": float(self.broker.capital),
                "paper_mode": bool(self.settings.paper_mode),
            }
            marks: dict[str, float] = {}
            for p in positions:
                sym = str(p.get("symbol") or "")
                if not sym:
                    continue
                px = self.market_data.mark_price(sym)
                if px:
                    marks[sym] = float(px)
            selected = self.selected
        if selected and selected not in marks:
            px = self.market_data.mark_price(selected)
            if px:
                marks[selected] = float(px)
        report = self.ws_reliability.reconcile_rest(
            trigger=trigger,
            positions=positions,
            orders=orders,
            account=account,
            marks=marks,
            resolve_gap=True,
        )
        acct = self.ws_reliability.recover_account_state(
            trigger=trigger,
            account=account,
            positions=positions,
        )
        self.audit.log_action(
            "ws_rest_reconcile",
            {"reconcile": report, "account_recovery": acct},
        )
        return {"reconcile": report, "account_recovery": acct}

    def _on_ws_reconnected(self, *, trigger: str) -> dict[str, Any]:
        self.recovery.on_websocket_reconnect()
        reconcile = self._ws_rest_reconcile(trigger=trigger)
        recovery = self.run_position_recovery(trigger=f"ws_reconnect:{trigger}")
        self.audit.log_action(
            "ws_reconnected",
            {"trigger": trigger, "reconcile": reconcile, "recovery_ready": recovery.get("ready")},
        )
        return {
            "ok": True,
            "trigger": trigger,
            "ws_reliability": self.ws_reliability.health(),
            "reconcile": reconcile,
            "position_recovery": recovery,
        }

    def ws_ingest_event(
        self,
        *,
        event_id: str,
        seq: int | None = None,
        stream: str = "public",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        result = self.ws_reliability.ingest_event(
            event_id=event_id,
            seq=seq,
            stream=stream,
            payload=payload,
        )
        if result.get("needs_reconcile"):
            reconcile = self._ws_rest_reconcile(trigger="sequence_gap")
            result = {**result, "reconcile": reconcile}
            # After gap fill, if WS still healthy, recovery may unblock
            if self.ws_reliability.trading_allowed() and self.recovery.trade_block_status().get(
                "block_reason"
            ) == "sequence_gap_detected":
                pass
        return result

    def ws_force_reconnect(self) -> dict[str, Any]:
        health = self.ws_reliability.attempt_reconnect()
        return self._on_ws_reconnected(trigger="manual_reconnect")

    def websocket_reliability(self) -> dict[str, Any]:
        return self.ws_reliability.snapshot()

    def testing_snapshot(self) -> dict[str, Any]:
        return self.testing.snapshot()

    def run_testing(self, suite: str | None = None) -> dict[str, Any]:
        """Step 8.4 — run one suite or all suites."""
        if suite:
            result = self.testing.run_suite(suite)
            # Keep last_run as single-suite wrap for UI
            self.testing._last = {
                "ok": bool(result.get("ok")),
                "step": "8.4",
                "engine": self.testing.name,
                "suites": [suite],
                "passed": 1 if result.get("ok") else 0,
                "total": 1,
                "results": [result],
                "live_order_placed": False,
                "profitability_promised": False,
            }
            self.audit.log_action("testing_suite", {"suite": suite, "ok": result.get("ok")})
            return {"ok": bool(result.get("ok")), "step": "8.4", **result}
        report = self.testing.run_all()
        self.audit.log_action(
            "testing_all",
            {"passed": report.get("passed"), "total": report.get("total"), "ok": report.get("ok")},
        )
        return report

    def production_launch_snapshot(self) -> dict[str, Any]:
        return self.launch.snapshot(capital=float(self.broker.capital))

    def free_architecture_snapshot(self) -> dict[str, Any]:
        return self.free_architecture.snapshot()

    def live_status(self) -> dict[str, Any]:
        live_acct = self.sync_live_account(force=False)
        return {
            "ok": True,
            "version": self.VERSION,
            "paper_mode": self.settings.paper_mode,
            "trading_enabled": self.settings.trading_enabled,
            "live_armed": self.settings.live_armed,
            "user_live_yes": self.launch.user_live_yes,
            "live_orders_enabled": self.settings.live_orders_enabled,
            "auto_trade": bool(getattr(self.settings, "auto_trade", False)),
            "live_permitted": self.launch._live_permitted(),
            "launch_stage": self.launch.stage,
            "binance_keys": self.private.configured,
            "pusher": self.pusher.snapshot(),
            "watchlist_size": self.settings.watchlist_size,
            "scan_universe_size": self.settings.scan_universe_size,
            "websocket_reliability": self.ws_reliability.snapshot(),
            "live_account": live_acct,
            "last_auto_place": self._last_auto_place,
        }

    def run_live_connectivity_test(self) -> dict[str, Any]:
        """Signed Binance smoke test + optional Pusher ping. No orders placed."""
        binance = self.private.connectivity_test()
        pusher = self.pusher.trigger(
            "ai-futures-pro",
            "live-test",
            {
                "ok": bool(binance.get("ok")),
                "ts": time.time(),
                "watchlist_size": self.settings.watchlist_size,
            },
        )
        # Keep WS reliability healthy in live mode
        try:
            self.ws_reliability.connect()
            ws = self.ws_reliability.snapshot()
        except Exception as exc:  # noqa: BLE001
            ws = {"ok": False, "error": str(exc)}
        if binance.get("ok") and binance.get("available_balance") is not None:
            try:
                bal = float(binance["available_balance"])
                if bal > 0:
                    self.broker.capital = bal
                    self.risk.capital = bal
                    if float(self.risk.start_equity) <= float(
                        self.settings.initial_capital_usdt
                    ) + 1e-6:
                        self.risk.start_equity = bal
                    else:
                        self.risk.start_equity = max(
                            float(self.risk.start_equity), bal
                        )
            except (TypeError, ValueError):
                pass
        result = {
            "ok": bool(binance.get("ok")),
            "step": "live_test",
            "orders_placed": False,
            "assumed_success": False,
            "binance": binance,
            "pusher": pusher,
            "websocket": ws,
            "live_status": self.live_status(),
        }
        self.audit.log_action("live_connectivity_test", {
            "ok": result["ok"],
            "orders_placed": False,
            "pusher_ok": bool(pusher.get("ok") or pusher.get("skipped")),
        })
        return result

    def signal_board(self) -> dict[str, Any]:
        """Summarize current watchlist / trade-candidate signals (top N)."""
        rows = []
        for w in self._sort_watchlist_by_score(self.watchlist or []):
            slim = self._slim_watch_row(w)
            rows.append(
                {
                    "symbol": slim.get("symbol"),
                    "decision": slim.get("decision"),
                    "should_trade": bool(slim.get("should_trade")),
                    "classification": slim.get("classification"),
                    "setup_score": slim.get("score") or slim.get("priority"),
                    "filter_passed": slim.get("filter_passed"),
                }
            )
        trades = []
        for w in self.trade_candidates or []:
            slim = self._slim_watch_row(w)
            trades.append(
                {
                    "symbol": slim.get("symbol"),
                    "decision": slim.get("decision") or w.get("decision"),
                    "score": slim.get("score") or w.get("score") or w.get("setup_score"),
                    "direction": w.get("decision") or slim.get("decision"),
                    "should_trade": bool(
                        slim.get("should_trade") or w.get("should_trade")
                    ),
                    "priority": slim.get("priority") or w.get("priority"),
                    "classification": slim.get("classification")
                    or w.get("classification_label")
                    or w.get("classification"),
                    "strategy_id": w.get("strategy_id")
                    or ((w.get("strategy_match") or {}).get("strategy_id")),
                }
            )
        by_decision: dict[str, int] = {}
        for r in rows:
            d = str(r.get("decision") or "WAIT")
            by_decision[d] = by_decision.get(d, 0) + 1
        return {
            "ok": True,
            "watchlist_n": len(rows),
            "trade_candidates_n": len(trades),
            "by_decision": by_decision,
            "watchlist": rows,
            "trade_candidates": trades,
            "last_scan": {
                "ts": (self.last_scan or {}).get("ts"),
                "trigger": (self.last_scan or {}).get("trigger"),
                "universe_size": (self.last_scan or {}).get("universe_size")
                or (self.last_scan or {}).get("eligible_pairs"),
                "idle": (self.last_scan or {}).get("idle"),
            },
            "target_watchlist_size": self.settings.watchlist_size,
        }

    def advance_launch_stage(self, target: str) -> dict[str, Any]:
        result = self.launch.advance_stage(target, actor="admin_api")
        self.audit.log_action("launch_stage", result)
        return result

    def reapply_conservative_risk(self) -> dict[str, Any]:
        result = self.launch.apply_to_risk_center(
            self.risk_controls,
            capital=float(self.broker.capital),
            force=True,
        )
        lim = self.risk_controls.limits
        self.risk.risk_per_trade_pct = float(lim.get("maximum_risk_per_trade_pct", 0.5))
        self.risk.max_risk_per_trade_pct = self.risk.risk_per_trade_pct
        self.risk.max_daily_loss_pct = float(lim.get("maximum_daily_loss_pct", 2.0))
        self.risk.leverage = float(lim.get("maximum_leverage", 3.0))
        self.broker.leverage = self.risk.leverage
        self.audit.log_action("conservative_risk_reapplied", result)
        return result

    def _exchange_api_ping(self, *, force: bool = False) -> tuple[bool | None, str | None]:
        """Cache public exchange_info ping so /api/state does not hammer Binance."""
        now = time.time()
        cache = getattr(self, "_api_ping_cache", None)
        if (
            not force
            and isinstance(cache, dict)
            and (now - float(cache.get("ts") or 0)) < 30.0
        ):
            return cache.get("ok"), cache.get("error")
        api_ok: bool | None = None
        api_err: str | None = None
        try:
            self.client.exchange_info()
            api_ok = True
        except Exception as exc:  # noqa: BLE001
            api_ok = False
            api_err = str(exc)
        self._api_ping_cache = {"ts": now, "ok": api_ok, "error": api_err}
        return api_ok, api_err

    def control_center(self, *, force_api_ping: bool = False) -> dict[str, Any]:
        """Phase 7 first-page Control Center — all KPIs always exposed."""
        from ai_futures_pro.dashboard.control_center import build_control_center

        api_ok, api_err = self._exchange_api_ping(force=force_api_ping)
        live_acct = self.sync_live_account(force=force_api_ping)
        # Positions/orders from exchange — never trust ghost local protectives alone
        exch = self.sync_exchange_positions_orders(
            force=force_api_ping, cancel_orphans=True
        )

        with self._lock:
            scan = dict(self.last_scan)
            # Attach live lists for scanner status counts
            scan["watchlist"] = list(self.watchlist)
            scan["trade_candidates"] = list(self.trade_candidates)
            open_pos = list(exch.get("positions") or self.broker.open_positions_dicts())
            open_ord = list(exch.get("orders") or self.broker.working_orders())
            ledger = list(self.broker.pnl_ledger)
            capital = float(self.broker.capital)
            avail = self.broker.available_margin()
            if live_acct.get("ok") and not live_acct.get("skipped"):
                if live_acct.get("total_wallet_balance") is not None:
                    capital = float(live_acct["total_wallet_balance"])
                if live_acct.get("available_balance") is not None:
                    avail = float(live_acct["available_balance"])
                if live_acct.get("unrealized_pnl") is not None and not open_pos:
                    # flat account — prefer exchange wallet over stale ledger optics
                    pass
            lev = float(self.broker.leverage)
            paper = bool(self.settings.paper_mode)
            rec = self.recovery.snapshot()
            risk_ok = self.risk.daily_ok(equity=capital)
            ws_rel = self.ws_reliability.health()

        cc = build_control_center(
            capital=capital,
            available_margin=avail,
            leverage=lev,
            open_positions=open_pos,
            open_orders=open_ord,
            pnl_ledger=ledger,
            mark_fn=self.market_data.mark_price,
            last_scan=scan,
            recovery=rec,
            risk_ok=risk_ok,
            risk_per_trade_pct=self.settings.risk_per_trade_pct,
            max_daily_loss_pct=self.settings.max_daily_loss_pct,
            paper_mode=paper,
            exchange_api_ok=api_ok,
            exchange_api_error=api_err,
            websocket_reliability=ws_rel,
        )
        cc["live_account"] = live_acct
        cc["exchange_exposure"] = {
            "ok": exch.get("ok"),
            "source": exch.get("source"),
            "position_count": exch.get("position_count")
            if exch.get("position_count") is not None
            else len(open_pos),
            "order_count": exch.get("order_count")
            if exch.get("order_count") is not None
            else len(open_ord),
            "open_symbols": exch.get("open_symbols") or [],
            "orphans_cancelled": exch.get("orphans_cancelled") or [],
        }
        cc["balance_source"] = live_acct.get("source") or ("paper_broker" if paper else "unknown")
        cc["auto_trade"] = bool(getattr(self.settings, "auto_trade", False))
        cc["last_auto_place"] = self._last_auto_place
        # Prefer exchange unrealized when live positions exist
        if live_acct.get("ok") and live_acct.get("unrealized_pnl") is not None:
            try:
                cc["unrealized_pnl"] = round(float(live_acct["unrealized_pnl"]), 4)
                if open_pos:
                    used = 0.0
                    for p in open_pos:
                        qty = float(p.get("qty") or 0)
                        entry = float(p.get("entry") or 0)
                        plev = float(p.get("leverage") or lev or 1)
                        used += abs(qty * entry) / max(plev, 1.0)
                    cc["used_margin"] = round(used, 4)
                    if live_acct.get("available_balance") is not None:
                        cc["available_balance"] = round(
                            float(live_acct["available_balance"]), 4
                        )
                    if live_acct.get("total_wallet_balance") is not None:
                        cc["total_account_balance"] = round(
                            float(live_acct["total_wallet_balance"])
                            + float(live_acct.get("unrealized_pnl") or 0),
                            4,
                        )
            except Exception:  # noqa: BLE001
                pass
        # Surface latest analysis decision summary so nothing important is hidden
        with self._lock:
            detail = self.detail
            selected = self.selected
        analysis_visible = None
        if detail and detail.get("report"):
            r = detail["report"]
            ai_score = r.get("ai_score")
            if r.get("setup_score") is not None:
                setup_score = r.get("setup_score")
            elif isinstance(ai_score, dict):
                setup_score = ai_score.get("total")
            else:
                setup_score = None
            analysis_visible = {
                "symbol": selected,
                "decision": r.get("decision"),
                "classification": r.get("classification_label") or r.get("classification"),
                "setup_score": setup_score,
                "should_trade": r.get("should_trade"),
                "confirm_score": r.get("confirm_score"),
                "risk_class": r.get("risk_class"),
                "reasons": r.get("reasons"),
                "calibrated_probability": r.get("calibrated_probability"),
                "signal_cancelled": r.get("signal_cancelled"),
                "layers_present": detail.get("layers_present"),
                "trade_decision": detail.get("trade_decision"),
                "hidden_from_admin": False,
            }
        cc["analysis_decision_visible"] = analysis_visible
        cc["hidden_from_admin"] = False
        return cc

    def ai_analysis_page(
        self, symbol: str | None = None, *, refresh: bool = False
    ) -> dict[str, Any]:
        """Step 7.2 — advanced per-coin AI Analysis Page (cached-first)."""
        from ai_futures_pro.dashboard.ai_analysis import build_ai_analysis_page

        sym = (symbol or "").upper() or None
        with self._lock:
            selected = self.selected
            detail = self.detail
            klines = list(self.klines[-80:])
        target = sym or selected
        age = None
        if detail and (detail.get("report") or {}).get("symbol") == target:
            age = time.time() - float(detail.get("refreshed_at") or 0)
        stale = age is None or age > 90.0
        need_refresh = bool(
            target
            and (
                refresh
                or not detail
                or (detail.get("report") or {}).get("symbol") != target
                or (refresh is False and not detail)
            )
        )
        # Force refresh only when caller asks, or we have no matching detail yet
        if need_refresh and (
            refresh
            or not detail
            or (detail.get("report") or {}).get("symbol") != target
        ):
            try:
                self._refresh_detail(target, trigger="analysis_page")
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "step": "7.2",
                    "engine": "ai_analysis_page_v1",
                    "symbol": target,
                    "error": f"{type(exc).__name__}: {exc}",
                    "hidden_from_admin": False,
                    "report": {
                        "symbol": target,
                        "decision": "WAIT",
                        "should_trade": False,
                        "reasons": ["analysis_refresh_failed"],
                    },
                }
            with self._lock:
                detail = self.detail
                klines = list(self.klines[-80:])
                selected = self.selected
            if detail and (detail.get("report") or {}).get("symbol") == target:
                age = time.time() - float(detail.get("refreshed_at") or 0)
        # Keep selected WS streams pinned to the analysis coin
        try:
            if target and getattr(self, "binance_ws", None) is not None:
                self.binance_ws.set_symbols(
                    [target, "BTCUSDT"] if target != "BTCUSDT" else ["BTCUSDT"]
                )
        except Exception:  # noqa: BLE001
            pass
        # Live Analysis Chart needs candles even when cached detail skipped
        # a full refresh (empty self.klines → blank chart / no overlays).
        if target and len(klines) < 20:
            try:
                fetched = self.market_data.klines(
                    target, self.settings.primary_timeframe, 120
                )
                if fetched:
                    klines = list(fetched[-120:])
                    with self._lock:
                        # Keep in sync for subsequent Analysis opens
                        if (self.selected or "").upper() == target or not self.klines:
                            self.klines = list(klines)
            except Exception:  # noqa: BLE001
                pass
        page = build_ai_analysis_page(
            detail,
            symbol=target or selected,
            klines=klines,
            cache_age_sec=age,
        )
        page["ws"] = {
            "reliability": self.ws_reliability.health(),
            "binance": self.binance_ws.snapshot()
            if getattr(self, "binance_ws", None) is not None
            else None,
        }
        return page

    def live_trading_page(self) -> dict[str, Any]:
        """Step 7.3 — Live Trading Page (exchange positions when live)."""
        from ai_futures_pro.dashboard.live_trading import build_live_trading_page

        paper = bool(self.settings.paper_mode)
        live = self._live_orders_active()
        lev = float(self.broker.leverage or self.settings.position_leverage or 5.0)
        positions: list[dict[str, Any]] = []
        if live and self.private is not None:
            exch = self.sync_exchange_positions_orders(force=True, cancel_orphans=True)
            positions = list(exch.get("positions") or [])
            if not exch.get("ok"):
                with self._lock:
                    positions = self.broker.open_positions_dicts()
        else:
            with self._lock:
                positions = self.broker.open_positions_dicts()
        return build_live_trading_page(
            open_positions=positions,
            leverage=lev,
            mark_fn=self.market_data.mark_price,
            paper_mode=paper,
            live_armed=live,
        )

    def strategy_management(self) -> dict[str, Any]:
        """Step 7.4 — Strategy enable/disable + validation proof packs."""
        return self.strategies.snapshot()

    def set_strategy_validation(
        self,
        strategy_id: str,
        *,
        evidence_pack: dict[str, Any] | None = None,
        stage: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Upgrade 7 — submit validation evidence / stage (no invented fills)."""
        result = self.strategies.set_validation(
            strategy_id,
            evidence_pack=evidence_pack,
            stage=stage,
            **kwargs,
        )
        if result.get("ok"):
            self.audit.log_action(
                "strategy_validation_update",
                {
                    "id": strategy_id,
                    "stage": (result.get("validation") or {}).get("validation_stage"),
                    "live_eligible": (result.get("validation") or {}).get("live_eligible"),
                    "proof_pack_complete": (result.get("validation") or {}).get(
                        "proof_pack_complete"
                    ),
                },
            )
        return {
            **result,
            "step": "7.4",
            "strategies": self.strategy_management(),
        }

    def set_strategy_enabled(self, strategy_id: str, enabled: bool) -> dict[str, Any]:
        result = self.strategies.set_enabled(strategy_id, enabled)
        if result.get("ok"):
            self.audit.log_action(
                "strategy_toggle",
                {"id": strategy_id, "enabled": enabled},
            )
            self.bus.publish(
                "strategy_toggle",
                {"id": strategy_id, "enabled": enabled},
            )
        return {
            **result,
            "step": "7.4",
            "strategies": self.strategy_management(),
        }

    def risk_control_center(self) -> dict[str, Any]:
        """Step 7.5 — Risk + Emergency Control Center snapshot."""
        return self.risk_controls.snapshot()

    def update_risk_limits(self, patch: dict[str, Any]) -> dict[str, Any]:
        result = self.risk_controls.update_limits(patch)
        if result.get("ok"):
            lim = result.get("limits") or {}
            if "maximum_risk_per_trade_pct" in lim:
                self.risk.risk_per_trade_pct = float(lim["maximum_risk_per_trade_pct"])
                self.risk.max_risk_per_trade_pct = self.risk.risk_per_trade_pct
            if "maximum_daily_loss_pct" in lim:
                self.risk.max_daily_loss_pct = float(lim["maximum_daily_loss_pct"])
            if "maximum_leverage" in lim:
                self.risk.leverage = float(lim["maximum_leverage"])
                self.broker.leverage = self.risk.leverage
            self.audit.log_action("risk_limits_update", result.get("changed") or {})
            self.bus.publish("risk_limits_update", result.get("changed") or {})
        return {**result, "step": "7.5", "risk_control_center": self.risk_control_center()}

    def set_bot_trading(self, enabled: bool) -> dict[str, Any]:
        result = self.risk_controls.set_bot_trading(enabled)
        self.audit.log_action("bot_trading_toggle", {"enabled": enabled})
        return {
            "ok": True,
            "step": "7.5",
            "protective_orders_cancelled": False,
            **result,
            "risk_control_center": self.risk_control_center(),
        }

    def set_emergency_pause(self, paused: bool) -> dict[str, Any]:
        result = self.risk_controls.set_emergency_pause(paused)
        self.audit.log_action(
            "emergency_pause",
            {
                "paused": paused,
                "protective_orders_cancelled": False,
            },
        )
        self.bus.publish("emergency_pause", {"paused": paused})
        return {**result, "step": "7.5", "risk_control_center": self.risk_control_center()}

    def set_emergency_stop(self, active: bool) -> dict[str, Any]:
        result = self.risk_controls.set_emergency_stop(active)
        self.audit.log_action(
            "emergency_stop",
            {"active": active, "protective_orders_cancelled": False},
        )
        return {**result, "step": "7.5", "risk_control_center": self.risk_control_center()}

    def _link_gate_outcome(
        self, position_id: str, closed: dict[str, Any] | None
    ) -> None:
        """Attach trade success/fail to the Gate Intelligence evaluation log."""
        if not closed:
            return
        try:
            snap = closed.get("analysis_snapshot") or {}
            gi = snap.get("gate_intelligence") or closed.get("gate_intelligence")
            self.gate_intelligence.link_outcome(
                position_id=str(position_id),
                trade_outcome=str(closed.get("trade_outcome") or ""),
                realized_pnl=float(closed.get("realized_pnl") or 0),
                close_reason=str(closed.get("close_reason") or ""),
                gate_intelligence=gi if isinstance(gi, dict) else None,
            )
        except Exception:
            pass

    def gate_intelligence_snapshot(self, *, limit: int = 40) -> dict[str, Any]:
        return self.gate_intelligence.snapshot(limit=limit)

    def trade_history_performance(self, *, limit: int = 50) -> dict[str, Any]:
        """Step 7.6 — Trade History & Performance snapshot."""
        snap = self.trade_history.snapshot(limit=limit)
        try:
            snap["gate_intelligence_log"] = self.gate_intelligence.snapshot(limit=20)
        except Exception:
            snap["gate_intelligence_log"] = {"ok": False}
        return snap

    def _resolve_strategy_name(self, smatch: dict[str, Any] | None) -> str:
        sm = smatch or {}
        ids = list(sm.get("matched_enabled") or sm.get("matched") or [])
        if not ids:
            return "Unassigned"
        sid = ids[0]
        row = self.strategies.get(str(sid))
        if row:
            return str(row.get("name") or sid)
        return str(sid)

    def _record_exit_history(self, ev: dict[str, Any]) -> None:
        """Update trade history from mark-path exits (TP/SL). Never invent fills."""
        pid = str(ev.get("position_id") or "")
        if not pid:
            return
        event = str(ev.get("event") or "")
        # Rejected / duplicate sync attempts must never inflate daily loss counters
        if (
            ev.get("error")
            or event == "stop_close_rejected_sync"
            or event.endswith("_rejected_sync")
            or (
                ev.get("double_close_prevented")
                and event not in {
                    "exchange_side_protective_stop",
                    "emergency_exit",
                    "stop_loss",
                    "partial_take_profit",
                }
                and float(ev.get("closed_qty") or 0) <= 0
            )
        ):
            return
        mark = ev.get("mark") or ev.get("fill_price") or ev.get("exit_price")
        if mark is None:
            return
        pnl_delta = ev.get("realized_pnl_delta")
        if pnl_delta is None:
            pnl_delta = ev.get("pnl") or 0.0
        closed_qty = ev.get("closed_qty")
        remaining = ev.get("remaining_qty")
        real_stop = event in {
            "exchange_side_protective_stop",
            "emergency_exit",
            "stop_loss",
        } or str(ev.get("rule") or "") in {
            "exchange_side_protective_stop",
            "emergency_exit",
        }
        fully = (
            bool(ev.get("close_all"))
            or (remaining is not None and float(remaining) <= 1e-12)
            or (real_stop and float(closed_qty or 0) > 0)
        )
        # Multi-TP may partially close
        if not fully and remaining is not None and float(remaining) > 1e-12:
            self.trade_history.record_partial(
                position_id=pid,
                exit_price=float(mark),
                closed_qty=float(closed_qty or 0),
                realized_pnl_delta=float(pnl_delta),
                remaining_qty=float(remaining),
                reason=str(ev.get("label") or ev.get("event") or "partial"),
            )
            return
        if not fully:
            return
        closed = self.trade_history.close_trade(
            position_id=pid,
            exit_price=float(mark),
            realized_pnl_delta=float(pnl_delta),
            closed_qty=float(closed_qty) if closed_qty is not None else None,
            reason=str(ev.get("rule") or ev.get("event") or "exit"),
        )
        self._link_gate_outcome(pid, closed)
        if closed:
            try:
                pnl = float(closed.get("realized_pnl"))
            except (TypeError, ValueError):
                pnl = None
            self.risk_controls.record_trade_result(
                win=bool(pnl is not None and pnl >= 0),
                trade_key=f"pos_event_close:{pid}",
                realized_pnl=pnl,
                close_reason=str(
                    closed.get("close_reason")
                    or ev.get("rule")
                    or ev.get("event")
                    or "exit"
                ),
            )
            try:
                # Drop ghost local protectives / leftover algos after flat
                self.sync_exchange_positions_orders(force=True, cancel_orphans=True)
            except Exception:  # noqa: BLE001
                pass

    def manual_close_position(self, position_id: str) -> dict[str, Any]:
        """Close entire paper position at mark — never invent fills."""
        if not self.settings.paper_mode:
            return {
                "ok": False,
                "error": "paper_mode_required",
                "assumed_success": False,
                "step": "7.3",
            }
        with self._lock:
            pos = next(
                (p for p in self.broker.positions if p.id == position_id and p.status == "open"),
                None,
            )
            if pos is None:
                return {"ok": False, "error": "position_not_found", "assumed_success": False}
            symbol = pos.symbol
            side = pos.side
            qty = float(pos.qty)
            entry = float(pos.entry)
        mark = self.market_data.mark_price(symbol)
        if mark is None:
            return {
                "ok": False,
                "error": "mark_price_unavailable",
                "assumed_success": False,
                "fills_invented": False,
            }
        sign = 1.0 if side.upper() == "LONG" else -1.0
        pnl = round((float(mark) - entry) * qty * sign, 6)
        with self._lock:
            applied = self.broker.apply_partial_close(
                position_id,
                closed_qty=qty,
                fill_price=float(mark),
                realized_pnl_delta=pnl,
                close_all=True,
            )
            if applied.get("ok"):
                self.stop_loss_mgr.sync.set_open_qty(position_id, 0.0)
                pos_row = applied.get("position") or {}
                self.store.upsert_position(
                    position_id,
                    symbol,
                    side,
                    "closed",
                    pos_row,
                )
                hist = self.trade_history.close_trade(
                    position_id=position_id,
                    exit_price=float(mark),
                    realized_pnl_delta=pnl,
                    closed_qty=qty,
                    reason="manual_close",
                )
                self._link_gate_outcome(position_id, hist)
                net = float((hist or {}).get("realized_pnl") or pnl)
                self.risk_controls.record_trade_result(
                    win=net >= 0,
                    trade_key=f"manual_close:{position_id}",
                    realized_pnl=net,
                    close_reason="manual_close",
                )
                self.audit.log_action(
                    "manual_close",
                    {**applied, "mark": mark, "fills_invented": False},
                    symbol=symbol,
                )
                self.bus.publish("manual_close", {"position_id": position_id, "mark": mark})
        return {
            **applied,
            "mark_price": mark,
            "assumed_success": False,
            "fills_invented": False,
            "step": "7.3",
            "action": "manual_close",
            "live_trading": self.live_trading_page(),
            "emergency_close": "admin_controlled",
            "protective_orders_cancelled": False,
            "trade_history": self.trade_history_performance(limit=20),
        }

    def partial_close_position(
        self, position_id: str, *, qty: float | None = None, pct: float | None = None
    ) -> dict[str, Any]:
        """Partial close at mark. Provide qty or pct (0-100)."""
        if not self.settings.paper_mode:
            return {
                "ok": False,
                "error": "paper_mode_required",
                "assumed_success": False,
                "step": "7.3",
            }
        with self._lock:
            pos = next(
                (p for p in self.broker.positions if p.id == position_id and p.status == "open"),
                None,
            )
            if pos is None:
                return {"ok": False, "error": "position_not_found", "assumed_success": False}
            symbol = pos.symbol
            side = pos.side
            open_qty = float(pos.qty)
            entry = float(pos.entry)
            multi_tp = dict(pos.multi_tp) if pos.multi_tp else None
            stop_mgmt = dict(pos.stop_mgmt) if pos.stop_mgmt else None
            stop = float(pos.stop)
        if pct is not None:
            close_qty = open_qty * (float(pct) / 100.0)
        elif qty is not None:
            close_qty = float(qty)
        else:
            return {"ok": False, "error": "qty_or_pct_required", "assumed_success": False}
        if close_qty <= 0:
            return {"ok": False, "error": "invalid_qty", "assumed_success": False}
        close_qty = min(close_qty, open_qty)
        mark = self.market_data.mark_price(symbol)
        if mark is None:
            return {
                "ok": False,
                "error": "mark_price_unavailable",
                "assumed_success": False,
                "fills_invented": False,
            }
        sign = 1.0 if side.upper() == "LONG" else -1.0
        pnl = round((float(mark) - entry) * close_qty * sign, 6)
        remaining = max(0.0, open_qty - close_qty)
        close_all = remaining <= 1e-12
        if multi_tp is not None:
            multi_tp = dict(multi_tp)
            multi_tp["remaining_qty"] = remaining
        if stop_mgmt is not None:
            stop_mgmt = dict(stop_mgmt)
            stop_mgmt["quantity"] = remaining
            sync = self.stop_loss_mgr.sync.sync_stop_order(
                position_id,
                stop_price=stop,
                quantity=remaining,
                reason="partial_close_manual",
            )
            stop_mgmt["protective_order"] = sync.get("order") or stop_mgmt.get(
                "protective_order"
            )
            stop_mgmt["order_sync"] = sync.get("sync")
        with self._lock:
            applied = self.broker.apply_partial_close(
                position_id,
                closed_qty=close_qty,
                fill_price=float(mark),
                realized_pnl_delta=pnl,
                new_stop=stop,
                multi_tp=multi_tp,
                stop_mgmt=stop_mgmt,
                close_all=close_all,
            )
            if applied.get("ok"):
                self.stop_loss_mgr.sync.set_open_qty(position_id, remaining)
                pos_row = applied.get("position") or {}
                self.store.upsert_position(
                    position_id,
                    symbol,
                    side,
                    "closed" if close_all else "open",
                    pos_row,
                )
                if close_all:
                    hist = self.trade_history.close_trade(
                        position_id=position_id,
                        exit_price=float(mark),
                        realized_pnl_delta=pnl,
                        closed_qty=close_qty,
                        reason="partial_close_final",
                    )
                    self._link_gate_outcome(position_id, hist)
                    net = float((hist or {}).get("realized_pnl") or pnl)
                    self.risk_controls.record_trade_result(
                        win=net >= 0,
                        trade_key=f"partial_close_final:{position_id}",
                        realized_pnl=net,
                        close_reason="partial_close_final",
                    )
                else:
                    self.trade_history.record_partial(
                        position_id=position_id,
                        exit_price=float(mark),
                        closed_qty=close_qty,
                        realized_pnl_delta=pnl,
                        remaining_qty=remaining,
                        reason="partial_close",
                    )
                self.audit.log_action(
                    "partial_close",
                    {
                        **applied,
                        "mark": mark,
                        "pct": pct,
                        "fills_invented": False,
                    },
                    symbol=symbol,
                )
                self.bus.publish(
                    "partial_close",
                    {"position_id": position_id, "qty": close_qty, "mark": mark},
                )
        return {
            **applied,
            "mark_price": mark,
            "closed_qty": close_qty,
            "remaining_qty": remaining,
            "assumed_success": False,
            "fills_invented": False,
            "step": "7.3",
            "action": "partial_close",
            "live_trading": self.live_trading_page(),
        }

    def modify_position_sl_tp(
        self,
        position_id: str,
        *,
        stop: float | None = None,
        take_profits: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Modify SL and/or TP on open paper position; sync protective stop."""
        if not self.settings.paper_mode:
            return {
                "ok": False,
                "error": "paper_mode_required",
                "assumed_success": False,
                "step": "7.3",
            }
        if stop is None and take_profits is None:
            return {"ok": False, "error": "stop_or_take_profits_required"}
        with self._lock:
            pos = next(
                (p for p in self.broker.positions if p.id == position_id and p.status == "open"),
                None,
            )
            if pos is None:
                return {"ok": False, "error": "position_not_found"}
            symbol = pos.symbol
            side = pos.side
            qty = float(pos.qty)
            entry = float(pos.entry)
            stop_mgmt = dict(pos.stop_mgmt) if pos.stop_mgmt else None
            cur_stop = float(pos.stop)

        new_stop = float(stop) if stop is not None else cur_stop
        # Sanity: SL must be on protective side of entry
        if side.upper() == "LONG" and new_stop >= entry:
            return {"ok": False, "error": "long_stop_must_be_below_entry"}
        if side.upper() == "SHORT" and new_stop <= entry:
            return {"ok": False, "error": "short_stop_must_be_above_entry"}

        if stop_mgmt is None:
            atr = abs(entry - new_stop) / 1.2 or entry * 0.01
            stop_mgmt = self.stop_loss_mgr.build_plan(
                side=side,
                entry=entry,
                structural_stop=new_stop,
                atr=atr,
                quantity=qty,
                symbol=symbol,
                position_id=position_id,
            )
        else:
            stop_mgmt = dict(stop_mgmt)
            stop_mgmt["effective_stop"] = new_stop
            stop_mgmt["quantity"] = qty
            stop_mgmt["initial_structural_sl"] = new_stop
        sync = self.stop_loss_mgr.sync.sync_stop_order(
            position_id,
            stop_price=new_stop,
            quantity=qty,
            reason="manual_modify_sl",
        )
        stop_mgmt["protective_order"] = sync.get("order") or stop_mgmt.get("protective_order")
        stop_mgmt["order_sync"] = sync.get("sync")
        stop_mgmt["effective_stop"] = new_stop

        with self._lock:
            applied = self.broker.modify_sl_tp(
                position_id,
                stop=new_stop,
                take_profits=take_profits,
                stop_mgmt=stop_mgmt,
            )
            if applied.get("ok"):
                pos_row = applied.get("position") or {}
                self.store.upsert_position(position_id, symbol, side, "open", pos_row)
                self.audit.log_action(
                    "modify_sl_tp",
                    {**applied, "fills_invented": False},
                    symbol=symbol,
                )
                self.bus.publish(
                    "modify_sl_tp",
                    {"position_id": position_id, "stop": new_stop},
                )
        return {
            **applied,
            "assumed_success": False,
            "fills_invented": False,
            "step": "7.3",
            "action": "modify_sl_tp",
            "order_sync": sync,
            "live_trading": self.live_trading_page(),
        }

    def state(self) -> dict[str, Any]:
        def _safe(label: str, fn):
            try:
                return fn()
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "page": label,
                    "hidden_from_admin": False,
                }

        # Sync live wallet before KPI assembly (never invent fills)
        live_acct = _safe("live_account", lambda: self.sync_live_account(force=False))
        cc = _safe("control_center", self.control_center)
        # Never block admin poll on Binance klines — Analysis page refreshes on demand.
        # Keep state light: drop deep_report (Step 3.x panels load via /api/analysis).
        analysis_page = _safe(
            "ai_analysis", lambda: self.ai_analysis_page(refresh=False)
        )
        if isinstance(analysis_page, dict) and analysis_page.get("deep_report") is not None:
            analysis_page = dict(analysis_page)
            analysis_page.pop("deep_report", None)
            rep = analysis_page.get("report")
            if isinstance(rep, dict):
                analysis_page["report"] = {
                    k: rep.get(k)
                    for k in (
                        "symbol",
                        "decision",
                        "setup_score",
                        "should_trade",
                        "reasons",
                        "candle_source",
                        "last_close",
                        "risk_class",
                        "classification",
                        "classification_label",
                    )
                }
        live_trading = _safe("live_trading", self.live_trading_page)
        strategy_mgmt = _safe("strategy_management", self.strategy_management)
        risk_cc = _safe("risk_control_center", self.risk_control_center)
        trade_hist = _safe("trade_history", self.trade_history_performance)
        signals = _safe("signal_board", self.signal_board)
        live_st = _safe("live_status", self.live_status)
        with self._lock:
            capital = float(self.broker.capital)
            if isinstance(live_acct, dict) and live_acct.get("ok") and not live_acct.get("skipped"):
                if live_acct.get("total_wallet_balance") is not None:
                    capital = float(live_acct["total_wallet_balance"])
            return {
                "ok": True,
                "product": "AI Expert Futures Trading System",
                "version": self.VERSION,
                "phase": 8,
                "architecture": "phase8_security_testing_launch_free",
                "architecture_map": dict(self.architecture),
                "db_namespace": self.settings.db_namespace,
                "app_root": str(self.settings.app_root),
                "data_dir": str(self.settings.data_dir),
                "legacy_bot": False,
                "paper_mode": self.settings.paper_mode,
                "trading_enabled": self.settings.trading_enabled,
                "live_armed": self.settings.live_armed,
                "auto_trade": bool(getattr(self.settings, "auto_trade", False)),
                "capital": capital,
                "risk_per_trade_pct": self.risk.risk_per_trade_pct,
                "position_leverage": self.risk.leverage,
                "position_sizing": self.risk.risk_schedule(),
                "watchlist": [
                    self._slim_watch_row(w)
                    for w in self._sort_watchlist_by_score(self.watchlist or [])
                ],
                "trade_candidates": [
                    self._slim_watch_row(w) for w in self.trade_candidates
                ],
                "last_scan": dict(self.last_scan),
                "selected": self.selected,
                # Slim detail — 100KB+ layers were making Signal/Analysis UI crawl
                "detail": self._slim_detail_for_state(self.detail),
                "klines": self.klines[-40:],
                "broker": self.broker.snapshot(),
                "positions": self.positions.snapshot(),
                "position_recovery": self.recovery.snapshot(),
                "new_trades_allowed": self.recovery.new_trades_allowed(),
                "control_center": cc,
                "ai_analysis": analysis_page,
                "live_trading": live_trading,
                "strategy_management": strategy_mgmt,
                "risk_control_center": risk_cc,
                "trade_history": (
                    {
                        **trade_hist,
                        "trades": list((trade_hist.get("trades") or [])[:25]),
                    }
                    if isinstance(trade_hist, dict) and trade_hist.get("ok") is not False
                    else trade_hist
                ),
                "signal_board": signals,
                "live_status": live_st,
                "live_account": live_acct,
                "last_auto_place": self._last_auto_place,
                "api_security": self.api_security.snapshot(),
                "websocket_reliability": self.ws_reliability.snapshot(),
                "testing": self.testing.snapshot(),
                "production_launch": self.launch.snapshot(capital=capital),
                "free_architecture": self.free_architecture.snapshot(),
                "storage": {
                    "cache": self.cache.stats(),
                    "db": self.store.stats(),
                },
                "schedule": {
                    "primary_timeframe": self.policy.primary_timeframe,
                    "scan_interval_sec": self.policy.scan_interval_sec,
                    "futures_intel_interval_sec": self.policy.futures_intel_interval_sec,
                    "position_mark_interval_sec": self.policy.position_mark_interval_sec,
                    "policy": "candle_close_event_interval_not_every_tick",
                    "seconds_to_next_candle_close": self.policy.seconds_to_next_candle_close(),
                },
                "events_tail": self.bus.recent(20),
                "error": self.error,
            }

    def paper_place_selected(self) -> dict[str, Any]:
        with self._lock:
            if not self.recovery.new_trades_allowed():
                gate = self.recovery.trade_block_status()
                return {
                    "ok": False,
                    "error": "new_trades_blocked_during_recovery",
                    "step": "6.6",
                    "trade_gate": gate,
                    "assumed_success": False,
                }
            # Step 8.3 — never trade on disconnected / stale WebSocket data
            # Live path may use signed REST account/positions as source of truth.
            ws_gate = self.ws_reliability.trade_gate()
            live_rest_ok = (
                (not self.settings.paper_mode)
                and bool(self.settings.live_orders_enabled)
                and bool(self.launch.user_live_yes)
                and bool(getattr(self.private, "configured", False))
            )
            if not ws_gate.get("allowed") and not live_rest_ok:
                return {
                    "ok": False,
                    "error": "websocket_unreliable_blocks_new_trades",
                    "step": "8.3",
                    "ws_gate": ws_gate,
                    "assumed_success": False,
                    "rule": "no_new_trades_on_stale_ws_price_or_position_data",
                }
            # Step 8.5 — launch stage + correlated combined risk + daily loss
            capital = float(self.broker.capital)
            risk_pct = float(
                self.risk_controls.limits.get(
                    "maximum_risk_per_trade_pct", self.risk.risk_per_trade_pct
                )
            )
            candidate_risk = capital * risk_pct / 100.0
            daily_ok = bool(self.risk.daily_ok(equity=capital))
            sym = self.selected or (
                (self.detail or {}).get("report") or {}
            ).get("symbol")
            # Live: correlate against exchange positions (ignore paper/ghost locals)
            if self._live_orders_active() and self.private is not None:
                try:
                    open_for_corr = [
                        {
                            "symbol": p.get("symbol"),
                            "side": (
                                "LONG"
                                if float(p.get("positionAmt") or 0) > 0
                                else "SHORT"
                            ),
                            "qty": abs(float(p.get("positionAmt") or 0)),
                        }
                        for p in self.private.position_risk()
                        if abs(float(p.get("positionAmt") or 0)) > 0
                    ]
                except Exception:  # noqa: BLE001
                    open_for_corr = self.broker.open_positions_dicts()
            else:
                open_for_corr = self.broker.open_positions_dicts()
            launch_gate = self.launch.trade_gate(
                open_positions=open_for_corr,
                candidate_symbol=str(sym) if sym else None,
                candidate_risk_usdt=candidate_risk if sym else None,
                capital=capital,
                daily_loss_ok=daily_ok,
                enabled_strategies=len(self.strategies.enabled_ids()),
            )
            if not launch_gate.get("allowed"):
                return {
                    "ok": False,
                    "error": "production_launch_gate_blocked",
                    "step": "8.5",
                    "launch_gate": launch_gate,
                    "assumed_success": False,
                    "rule": "daily_loss_and_correlated_combined_risk_block_new_trades",
                }
            # Step 8.2 — withdrawal disabled + futures-only permissions
            try:
                self.api_security.assert_trade_permission(kind="futures")
            except PermissionError as exc:
                return {
                    "ok": False,
                    "error": str(exc),
                    "step": "8.2",
                    "assumed_success": False,
                }
            # Step 7.5 — Risk / Emergency Control Center gate (pause ≠ cancel protective)
            open_n, used_margin, _existing_lev = self._pretrade_exposure()
            # Gate the *new* order's leverage — not max leverage of already-open positions
            # (an older 5x fill must not block a 3x entry against a 3x RCC cap).
            intended_leverage = float(
                self.broker.leverage
                or self.risk.leverage
                or self.settings.position_leverage
                or 1.0
            )
            rcc_gate = self.risk_controls.pretrade_gate(
                open_positions=open_n,
                used_margin=used_margin,
                capital=float(self.broker.capital),
                leverage=intended_leverage,
                equity=float(self.broker.capital),
                start_equity=float(self.risk.start_equity),
            )
            if not rcc_gate.get("ok"):
                return {
                    "ok": False,
                    "error": "risk_control_center_blocked",
                    "step": "7.5",
                    "risk_gate": rcc_gate,
                    "protective_orders_cancelled": False,
                    "assumed_success": False,
                }
            if not self.detail or not isinstance(self.detail.get("report"), dict):
                return {"ok": False, "error": "no_trade_ready_plan"}
            rep = self.detail["report"]
            plan = self.detail.get("plan")
            risk = self.detail.get("risk") or {}
            if rep.get("signal_cancelled"):
                return {"ok": False, "error": "signal_cancelled_data_quality"}
            from ai_futures_pro.decision.trade_decision import build_trade_decision
            from ai_futures_pro.scanner.rank import MIN_TRADE_SCORE, score_trade_worthiness

            # Resolve scan-board authority before WAIT/plan vetoes.
            # Detail may briefly show WAIT (old counter-trend demote / race) while
            # the completed board already has LONG/SHORT ≥70 — rebuild plan from board.
            sym_u = str(rep.get("symbol") or sym or "").upper()
            cand_snap = next(
                (
                    c
                    for c in (self.trade_candidates or [])
                    if str(c.get("symbol") or "").upper() == sym_u
                ),
                None,
            )
            if cand_snap is None:
                cand_snap = next(
                    (
                        w
                        for w in (self.watchlist or [])
                        if str(w.get("symbol") or "").upper() == sym_u
                        and (
                            w.get("should_trade")
                            or w.get("selected_for_trade")
                        )
                    ),
                    None,
                )
            # Fall back to watchlist row for plan rebuild metadata (not entry authority alone)
            board_row = cand_snap or next(
                (
                    w
                    for w in (self.watchlist or [])
                    if str(w.get("symbol") or "").upper() == sym_u
                ),
                None,
            )
            scan_score = float(
                (cand_snap or board_row or {}).get("setup_score")
                or (cand_snap or board_row or {}).get("score")
                or 0
            )
            scan_side = str(
                (cand_snap or board_row or {}).get("decision") or ""
            ).upper()
            detail_side = str(rep.get("decision") or "").upper()
            listed_candidate = any(
                str(c.get("symbol") or "").upper() == sym_u
                for c in (self.trade_candidates or [])
            )
            # Entry authority: trade_candidates / should_trade board only (not raw light scores)
            scan_board_ready = bool(
                scan_score >= MIN_TRADE_SCORE
                and scan_side in {"LONG", "SHORT"}
                and (
                    listed_candidate
                    or (cand_snap or {}).get("should_trade")
                    or (cand_snap or {}).get("selected_for_trade")
                )
            )
            if scan_board_ready and (
                detail_side not in {"LONG", "SHORT"} or detail_side != scan_side or not plan
            ):
                # Align detail to scan side and synthesize SL/TP — never invent fills,
                # only brackets from last_close + ATR already on the report.
                atr = float(
                    (rep.get("layers") or {}).get("technical", {}).get("atr")
                    or (rep.get("volatility") or {}).get("atr")
                    or float(rep.get("last_close") or 0) * 0.01
                )
                last = float(rep.get("last_close") or 0)
                if last <= 0 or atr <= 0:
                    return {"ok": False, "error": "no_trade_ready_plan"}
                fam = (
                    (rep.get("adaptive_entry") or {}).get("family")
                    or rep.get("strategy_family")
                    or ((rep.get("trade_decision") or {}).get("strategy_family"))
                )
                sl_prof = (
                    (rep.get("adaptive_entry") or {}).get("sl_tp_profile")
                    or rep.get("sl_tp_profile")
                    or ((rep.get("trade_decision") or {}).get("sl_tp_profile"))
                )
                plan_obj = build_scaled_plan(
                    scan_side,
                    last,
                    atr,
                    strategy_family=fam,
                    sl_tp_profile=sl_prof if isinstance(sl_prof, dict) else None,
                )
                plan = plan_obj.to_dict()
                rep = dict(rep)
                rep["decision"] = scan_side
                plan, drr = apply_dynamic_rr_to_plan(
                    plan, entry=last, report=rep, atr=atr
                )
                rep["dynamic_rr"] = drr
                # Keep counter-trend sizing if MTF tagged elevated risk
                if not rep.get("risk_class"):
                    mtf_cls = (
                        (rep.get("multi_timeframe") or {}).get("classification") or {}
                    )
                    if mtf_cls.get("counter_trend") or mtf_cls.get("alignment") == "counter_trend":
                        rep["risk_class"] = (
                            mtf_cls.get("risk_class") or "counter_trend_elevated"
                        )
                        rep["risk_size_mult"] = float(
                            mtf_cls.get("risk_size_mult") or 0.5
                        )
                risk = self.risk.evaluate_plan(
                    scan_side,
                    last,
                    plan["stop_loss"],
                    plan["take_profits"],
                    risk_class=rep.get("risk_class"),
                    risk_size_mult=float(rep.get("risk_size_mult") or 1.0),
                    report=rep,
                    dynamic_rr=drr,
                    atr=atr,
                )
                self.detail = dict(self.detail)
                self.detail["report"] = rep
                self.detail["plan"] = plan
                self.detail["risk"] = risk
                detail_side = scan_side
            if rep.get("decision") not in {"LONG", "SHORT"}:
                return {"ok": False, "error": "wait_only"}
            if not plan:
                return {"ok": False, "error": "no_trade_ready_plan"}
            # Step 8.6 — free-only: never trade on missing/fake free market data
            free_gate = self.free_architecture.trade_gate(
                report=rep,
                futures_intel=rep.get("futures_intel")
                if isinstance(rep.get("futures_intel"), dict)
                else None,
            )
            if not free_gate.get("allowed"):
                return {
                    "ok": False,
                    "error": "free_architecture_gate_blocked",
                    "step": "8.6",
                    "free_gate": free_gate,
                    "assumed_success": False,
                    "rule": "skip_trade_on_missing_free_data_never_fake",
                }
            smatch = rep.get("strategy_match") or self.strategies.match_report(rep)
            if smatch.get("blocked_by_disabled_strategies"):
                return {
                    "ok": False,
                    "error": "strategy_disabled",
                    "step": "7.4",
                    "strategy_match": smatch,
                    "assumed_success": False,
                }

            # Detail builds SL/TP plan; completed scan board is entry authority.
            # Re-scoring detail must not veto a ≥70 scan candidate on the same cycle.
            td = build_trade_decision(rep, plan=plan, risk=risk)
            rep["trade_decision"] = td
            worth = score_trade_worthiness(rep)
            # Permanent rule: completed scan board (≥70 + side) authorizes entry.
            # Detail is for plan/brackets only — it must not veto the same-cycle signal.
            scan_entry_ok = bool(
                scan_board_ready and detail_side == scan_side and plan
            )
            # Macro / MTF direction gate — never place against 1D, or on counter_trend /
            # LTF-vs-HTF tags (those were longing while 1D was bearish).
            mtf_cls = (rep.get("multi_timeframe") or {}).get("classification") or {}
            gates = mtf_cls.get("gates") or {}
            macro_1d = str(gates.get("macro_1d") or "").lower()
            primary_4h = str(gates.get("primary_4h") or "").lower()
            align = str(mtf_cls.get("alignment") or "")
            side_u = str(rep.get("decision") or detail_side or scan_side or "").upper()
            macro_against = (
                (side_u == "LONG" and macro_1d == "bearish")
                or (side_u == "SHORT" and macro_1d == "bullish")
            )
            htf_unified_against = (
                (side_u == "LONG" and macro_1d == "bearish" and primary_4h == "bearish")
                or (side_u == "SHORT" and macro_1d == "bullish" and primary_4h == "bullish")
            )
            if (
                align in {"counter_trend", "ltf_against_htf"}
                or macro_against
                or htf_unified_against
            ):
                return {
                    "ok": False,
                    "error": "mtf_macro_against_side",
                    "alignment": align,
                    "macro_1d": macro_1d,
                    "primary_4h": primary_4h,
                    "side": side_u,
                    "narrative": mtf_cls.get("narrative"),
                    "assumed_success": False,
                    "rule": "place_only_with_1d_agree_not_counter_trend",
                    "scan_score": scan_score or None,
                }
            # Entry-filter blocks (price/RSI/RR/HTF/volume/stale) — never reverse side
            trade_blocks = td.get("trade_blocks") or {}
            if trade_blocks and not trade_blocks.get("ok", True):
                return {
                    "ok": False,
                    "error": "trade_block_filter",
                    "trade_blocks": trade_blocks,
                    "primary": trade_blocks.get("primary"),
                    "side": side_u,
                    "assumed_success": False,
                    "rule": "entry_filters_never_reverse_side",
                    "scan_score": scan_score or None,
                }
            # Upgrade 4 — Market Regime Detection (per-coin strategy route)
            from ai_futures_pro.decision.market_regime import run_market_regime_engine
            from ai_futures_pro.decision.late_entry import run_late_entry_protection
            from ai_futures_pro.decision.adaptive_entry import run_adaptive_entry
            from ai_futures_pro.decision.trade_decision import candle_entry_quality

            candle = td.get("candle_entry") or candle_entry_quality(rep, side_u)
            live_mode_flag = bool(
                self.settings.live_armed
                and not self.settings.paper_mode
                and self.settings.trading_enabled
            )
            mreg = td.get("market_regime") or rep.get("market_regime")
            if not isinstance(mreg, dict) or mreg.get("engine") != "market_regime_engine_v1":
                mreg = run_market_regime_engine(
                    rep,
                    strategy_validation=self.strategies.validation_map(),
                    live_mode=live_mode_flag,
                    paper_mode=bool(self.settings.paper_mode) or not live_mode_flag,
                )
            if mreg and mreg.get("allow_entry") is False:
                return {
                    "ok": False,
                    "error": "market_regime_wait",
                    "market_regime": mreg,
                    "regime": mreg.get("regime"),
                    "action": mreg.get("action"),
                    "primary": mreg.get("wait_reason"),
                    "side": side_u,
                    "assumed_success": False,
                    "rule": "per_coin_regime_routes_strategy_not_one_logic_for_all",
                    "scan_score": scan_score or None,
                }
            # Apply regime risk shrink on place path
            if mreg.get("risk_size_mult") is not None:
                rep = dict(rep)
                rep["risk_size_mult"] = min(
                    float(rep.get("risk_size_mult") or 1.0),
                    float(mreg.get("risk_size_mult") or 1.0),
                )
                rep["market_regime"] = mreg
            # Upgrade 2 — Late Entry Protection (ATR extension / S-R room / no FOMO)
            late = td.get("late_entry") or rep.get("late_entry")
            if not isinstance(late, dict) or late.get("engine") != "late_entry_protection_v1":
                late = run_late_entry_protection(
                    rep,
                    decision=side_u,
                    candle=candle,
                    tracker=self.missed_entries,
                    symbol=str(rep.get("symbol") or ""),
                )
            if late and late.get("late"):
                return {
                    "ok": False,
                    "error": "late_entry_blocked",
                    "late_entry": late,
                    "primary": late.get("primary"),
                    "status": late.get("status"),
                    "side": side_u,
                    "assumed_success": False,
                    "rule": "late_entry_block_until_pullback_plus_confirmation",
                    "scan_score": scan_score or None,
                }
            # Adaptive Entry Engine — family-specific gates (sweep not always required)
            live_mode = bool(
                self.settings.live_armed
                and not self.settings.paper_mode
                and self.settings.trading_enabled
            )
            pilot = self._controlled_live_pilot_active()
            adaptive = td.get("adaptive_entry") or rep.get("adaptive_entry")
            if (
                not isinstance(adaptive, dict)
                or adaptive.get("engine") != "adaptive_entry_engine_v1"
                or bool(adaptive.get("controlled_live_pilot")) != pilot
            ):
                adaptive = run_adaptive_entry(
                    rep,
                    decision=side_u,
                    plan=plan,
                    risk=(self.detail or {}).get("risk"),
                    strategy_validation=self.strategies.validation_map(),
                    live_mode=live_mode,
                    paper_mode=bool(self.settings.paper_mode) or not live_mode,
                    controlled_live_pilot=pilot,
                )
            if adaptive and not adaptive.get("ok"):
                return {
                    "ok": False,
                    "error": "adaptive_entry_not_ready",
                    "adaptive_entry": adaptive,
                    "failed_step": adaptive.get("failed_step"),
                    "family": adaptive.get("family"),
                    "side": side_u,
                    "assumed_success": False,
                    "rule": "adaptive_family_gates_not_one_size_fits_all",
                    "scan_score": scan_score or None,
                }
            # Candle confirmation still required for chase protection
            if not candle.get("ok"):
                # Trend pullback / range may already encode confirm in adaptive;
                # still block explicit chase rejects.
                reason = str(candle.get("reason") or "")
                if "chase" in reason or "wait_" in reason or not adaptive.get("ok"):
                    return {
                        "ok": False,
                        "error": "candle_entry_not_confirmed",
                        "candle_entry": candle,
                        "side": side_u,
                        "assumed_success": False,
                        "rule": "trend_ne_entry_need_pullback_zone_pressure_fade_candle",
                        "scan_score": scan_score or None,
                    }
            # Entry Decision Engine — closes naked trend-chase; live promotion
            from ai_futures_pro.decision.entry_decision_engine import (
                run_entry_decision_engine,
            )

            advanced = td.get("advanced_entry") or rep.get("advanced_entry") or {}
            ede = td.get("entry_decision_engine") or rep.get("entry_decision_engine")
            if (
                not isinstance(ede, dict)
                or ede.get("engine") != "entry_decision_engine_v1"
                or bool(ede.get("controlled_live_pilot")) != pilot
            ):
                ede = run_entry_decision_engine(
                    rep,
                    decision=side_u,
                    candle=candle,
                    advanced=advanced,
                    strategy_match=smatch or rep.get("strategy_match"),
                    strategy_validation=self.strategies.validation_map(),
                    paper_mode=bool(self.settings.paper_mode) or not live_mode,
                    live_mode=live_mode,
                    controlled_live_pilot=pilot,
                )
            # If adaptive already validated family OK, don't double-block on EDE
            # trend_chase when adaptive selected trend_pullback with gates pass.
            if not ede.get("ok") and adaptive.get("ok"):
                if ede.get("primary") in {
                    "trend_following_entry_disabled",
                    "pullback_confirmation_required",
                    "strategy_not_proven_vs_baseline",
                } and (
                    adaptive.get("family") == "trend_pullback"
                    or adaptive.get("controlled_live_pilot_authorized")
                ):
                    ede = {
                        **ede,
                        "ok": True,
                        "overridden_by": "adaptive_entry_engine_v1",
                        "controlled_live_pilot_authorized": True,
                    }
            if not ede.get("ok"):
                return {
                    "ok": False,
                    "error": "entry_decision_engine_blocked",
                    "entry_decision_engine": ede,
                    "primary": ede.get("primary"),
                    "setup_family": ede.get("setup_family"),
                    "side": side_u,
                    "assumed_success": False,
                    "rule": "new_entry_decision_engine_not_threshold_tweaks",
                    "scan_score": scan_score or None,
                }
            # Sweep-less live hard rule (also inside adaptive; reinforce here)
            if (
                live_mode
                and adaptive.get("ok")
                and not adaptive.get("sweep_present")
                and adaptive.get("live_blocked_sweep_less_unvalidated")
                and not adaptive.get("controlled_live_pilot_authorized")
            ):
                return {
                    "ok": False,
                    "error": "sweep_less_strategy_needs_validation_before_live",
                    "adaptive_entry": adaptive,
                    "family": adaptive.get("family"),
                    "assumed_success": False,
                    "rule": "sweep_less_strategies_need_backtest_and_paper_before_live",
                    "scan_score": scan_score or None,
                }
            if not (
                td.get("should_trade")
                or worth.get("should_trade")
                or (scan_entry_ok and candle.get("ok"))
            ):
                return {
                    "ok": False,
                    "error": "classification_not_tradeable",
                    "trade_decision": td.get("output") or td,
                    "classification": td.get("classification"),
                    "trade_worthiness": worth,
                    "scan_score": scan_score or None,
                }
            if scan_entry_ok:
                rep["should_trade"] = True
                td["should_trade"] = True
                td["setup_score"] = scan_score
                td["entry_authority"] = "scan_board"
                td["scan_score"] = scan_score
            else:
                rep["should_trade"] = True
            # Step 6.2 — size only next pending entry from remaining risk
            # Align risk engine capital with live broker before sizing / daily gate
            live_cap = float(self.broker.capital or self.settings.initial_capital_usdt)
            self.risk.capital = live_cap
            if float(self.risk.start_equity) < live_cap:
                self.risk.start_equity = live_cap
            # Upgrade 3 — refresh Dynamic Net RR on the live place plan
            atr_place = float(
                (rep.get("layers") or {}).get("technical", {}).get("atr")
                or (rep.get("volatility") or {}).get("atr")
                or float(rep.get("last_close") or 0) * 0.01
            )
            plan, drr_place = apply_dynamic_rr_to_plan(
                dict(plan),
                entry=float(rep["last_close"]),
                report=rep,
                atr=atr_place,
            )
            rep["dynamic_rr"] = drr_place
            self.detail["plan"] = plan
            if drr_place and not drr_place.get("ok"):
                return {
                    "ok": False,
                    "error": "dynamic_rr_not_met",
                    "dynamic_rr": drr_place,
                    "primary": drr_place.get("primary"),
                    "gross_rr": drr_place.get("gross_rr"),
                    "net_rr": drr_place.get("net_rr"),
                    "assumed_success": False,
                    "rule": "gate_on_net_rr_not_gross_atr_multiple_alone",
                    "scan_score": scan_score or None,
                }
            # Refresh risk allowance with synced capital + current RR plan
            risk = self.risk.evaluate_plan(
                str(rep.get("decision") or plan.get("side") or "LONG"),
                float(rep["last_close"]),
                float(plan["stop_loss"]),
                list(plan.get("take_profits") or []),
                risk_class=rep.get("risk_class"),
                risk_size_mult=float(rep.get("risk_size_mult") or 1.0),
                report=rep,
                dynamic_rr=drr_place,
                atr=atr_place,
            )
            self.detail["risk"] = risk
            if risk and not risk.get("allowed", True):
                return {"ok": False, "error": "risk_blocked", "risk": risk}
            me_plan = self.detail.get("multi_entry")
            next_leg = self.multi_entry.size_next_entry(
                me_plan or self.multi_entry.from_scaled_plan(
                    plan,
                    capital=live_cap,
                    risk_per_trade_pct=self.settings.risk_per_trade_pct,
                    risk_size_mult=float(rep.get("risk_size_mult") or 1.0),
                    symbol=rep["symbol"],
                ),
                mark_price=float(rep["last_close"]),
                stop_loss=float(plan["stop_loss"]),
            )
            if not next_leg.get("ok"):
                return {
                    "ok": False,
                    "error": next_leg.get("error") or "multi_entry_blocked",
                    "next_entry": next_leg,
                }
            notional = float(next_leg.get("notional") or 0.0)
            entry_px = float(next_leg.get("price") or rep["last_close"])
            qty = float(next_leg.get("qty") or 0.0)
            # Step 6.3 — attach multi-TP plan sized to this fill qty
            tp_plan = self.multi_tp.from_scaled_plan(
                plan,
                quantity=qty,
                entry=entry_px,
                symbol=rep["symbol"],
            )
            # Step 6.4 — stop management with order sync (single protective stop)
            atr_place = float(
                (rep.get("layers") or {}).get("technical", {}).get("atr")
                or (rep.get("volatility") or {}).get("atr")
                or abs(entry_px - float(plan["stop_loss"])) / 1.2
                or entry_px * 0.01
            )
            # position id assigned after place — build then rebind
            sl_plan = self.stop_loss_mgr.from_scaled_plan(
                plan,
                entry=entry_px,
                atr=atr_place,
                quantity=qty,
                symbol=rep["symbol"],
            )
            result = self.execution.place(
                symbol=rep["symbol"],
                side=rep["decision"],
                entry=entry_px,
                stop=float(sl_plan.get("effective_stop") or plan["stop_loss"]),
                tps=list(plan["take_profits"]),
                notional=notional,
                qty=qty,
                mark_price=float(rep["last_close"]),
                multi_tp=tp_plan,
                stop_mgmt=sl_plan,
                leverage=float(
                    self.broker.leverage
                    or self.risk.leverage
                    or self.settings.position_leverage
                    or 5.0
                ),
            )
            self.detail["execution_safety"] = result.get("safety") or result.get("confirmation")
            if not result.get("ok"):
                # Never assume fill without confirmation / safety pass
                return {
                    **result,
                    "assumed_success": False,
                    "confirmed": bool(result.get("confirmed")),
                }
            if result.get("ok"):
                if result.get("confirmed") or result.get("mode") == "live":
                    self._entry_opened_at[str(rep.get("symbol") or "").upper()] = (
                        time.time()
                    )
                filled = self.multi_entry.apply_fill(
                    next_leg.get("plan") or me_plan or {},
                    label=str(next_leg.get("label") or "E1"),
                    fill_price=entry_px,
                    qty=qty,
                    stop_loss=float(plan["stop_loss"]),
                )
                if filled.get("ok"):
                    self.detail["multi_entry"] = filled["plan"]
                    self.detail["next_entry"] = self.multi_entry.size_next_entry(
                        filled["plan"]
                    )
                self.detail["multi_tp"] = tp_plan
                # Rebind stop plan to real paper position id for sync claims
                pos = result.get("position") or {}
                if pos.get("id"):
                    sl_plan["position_id"] = pos["id"]
                    self.stop_loss_mgr.sync.register_position(
                        pos["id"],
                        quantity=qty,
                        stop_order_id=(sl_plan.get("protective_order") or {}).get(
                            "order_id"
                        ),
                    )
                    synced = self.stop_loss_mgr.sync.sync_stop_order(
                        pos["id"],
                        stop_price=float(sl_plan.get("effective_stop") or plan["stop_loss"]),
                        quantity=qty,
                        reason="paper_place_bind",
                    )
                    sl_plan["protective_order"] = synced.get("order") or sl_plan.get(
                        "protective_order"
                    )
                    sl_plan["order_sync"] = synced.get("sync")
                    # Update broker position stop_mgmt with rebound id
                    for p in self.broker.positions:
                        if p.id == pos["id"]:
                            p.stop_mgmt = sl_plan
                            break
                self.detail["stop_mgmt"] = sl_plan
                result["multi_entry_fill"] = {
                    "label": next_leg.get("label"),
                    "risk_usdt": next_leg.get("risk_usdt"),
                    "remaining_risk_usdt": (filled.get("plan") or {}).get(
                        "remaining_risk_usdt"
                    ),
                    "fills_guaranteed": False,
                }
                result["multi_tp"] = {
                    "step": "6.3",
                    "targets": [
                        {"label": t["label"], "exit_pct": t["exit_pct"], "price": t["price"]}
                        for t in tp_plan.get("targets") or []
                    ],
                    "rule": tp_plan.get("rule"),
                }
                result["stop_mgmt"] = {
                    "step": "6.4",
                    "effective_stop": sl_plan.get("effective_stop"),
                    "rules": sl_plan.get("rules"),
                    "protective_order": sl_plan.get("protective_order"),
                    "order_sync_required": True,
                }
                result["execution_safety"] = {
                    "step": "6.5",
                    "preflight_ok": True,
                    "confirmed": True,
                    "assumed_success": False,
                    "order_id": result.get("order_id"),
                    "checks_passed": list(SAFETY_CHECKS),
                }
                if result.get("order_id"):
                    self.recovery.register_client_order_id(str(result["order_id"]))
                result["position_recovery"] = {
                    "step": "6.6",
                    "new_trades_allowed": self.recovery.new_trades_allowed(),
                }
        if result.get("ok") and result.get("position"):
            pos = result["position"]
            self.store.upsert_position(
                pos["id"], pos["symbol"], pos["side"], pos["status"], pos
            )
            # Step 7.6 — open trade history row with analysis snapshot
            hist = self.trade_history.open_trade(
                position_id=pos["id"],
                symbol=pos["symbol"],
                side=pos["side"],
                entry_price=float(pos.get("entry") or entry_px),
                stop=float(sl_plan.get("effective_stop") or plan["stop_loss"]),
                take_profits=list(plan.get("take_profits") or []),
                qty=float(pos.get("qty") or qty),
                report=rep,
                signal_generation_time=float(
                    rep.get("signal_ts") or rep.get("ts") or time.time()
                ),
                notional=notional,
                strategy_name=self._resolve_strategy_name(smatch),
                ai_model_version=str(
                    ((rep.get("ai_models") or {}).get("engine"))
                    or ((rep.get("models") or {}).get("engine"))
                    or "ai_model_stack_v1"
                ),
            )
            try:
                gi = (
                    (rep.get("gate_intelligence") if isinstance(rep, dict) else None)
                    or ((rep.get("trade_decision") or {}).get("gate_intelligence") if isinstance(rep, dict) else None)
                )
                if isinstance(gi, dict):
                    self.gate_intelligence.record_evaluation(
                        gi,
                        position_id=str(pos["id"]),
                        placed=True,
                        dedupe_sec=0,
                    )
            except Exception:
                pass
            result["trade_history_row"] = {
                "id": hist.get("id"),
                "strategy_name": hist.get("strategy_name"),
                "ai_model_version": hist.get("ai_model_version"),
                "fees": hist.get("fees"),
                "step": "7.6",
            }
            self.audit.log_action("paper_place", result, symbol=pos["symbol"])
            self.bus.publish("paper_place", result)
        return result

    def audit_history(self, limit: int = 50) -> dict[str, Any]:
        return self.audit.history(limit)
