"""Professional Regression Trend defaults for VBR (quality labels, real setups)."""

from __future__ import annotations

from pathlib import Path

import pytest

from spot_ta_bot.modules.analysis.regression import (
    RegressionConfig,
    apply_professional_regression_upgrade,
    classify_regression_trend,
    least_squares_linear_regression,
    load_regression_settings,
)


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("REGRESSION_SETTINGS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("REG_PROFESSIONAL_UPGRADE", "1")
    return tmp_path


def test_professional_defaults(env: Path) -> None:
    cfg = apply_professional_regression_upgrade(RegressionConfig(), force=True)
    assert cfg.min_r_squared >= 0.45
    assert cfg.min_slope_norm >= 2.0
    assert cfg.sideways_slope_norm >= 1.0
    assert cfg.block_bullish_on_downtrend_regime is True
    again = load_regression_settings(RegressionConfig())
    assert again.min_r_squared >= 0.45


def test_weak_fit_is_sideways_not_bullish() -> None:
    # Flat-ish noisy series → low R² should not print bullish under new floors
    closes = [100.0 + ((i % 5) - 2) * 0.05 for i in range(80)]
    fit = least_squares_linear_regression(closes)
    candles = [
        {"open": c, "high": c + 0.1, "low": c - 0.1, "close": c, "volume": 1.0} for c in closes
    ]
    out = classify_regression_trend(
        source_values=closes,
        slope=float(fit["slope"]),
        r_squared=0.15,  # below 0.45
        predicted=list(fit["predicted"]),
        candles=candles,
        cfg=RegressionConfig(),
        residual_std=float(fit.get("residual_std") or 0.1),
    )
    assert out["classification"] == "sideways"
    assert "insufficient_trend_fit" in out["reasons"] or not out["fit_ok"]


def test_baseline_bias_frac_is_enforced() -> None:
    # Strong up slope but price clearly skewed below the line → not bullish
    n = 60
    predicted = [100.0 + i * 0.5 for i in range(n)]
    closes = [p - 2.0 for p in predicted]  # mean residual well below hug tolerance
    candles = [
        {"open": c, "high": c + 0.2, "low": c - 0.2, "close": c, "volume": 1.0} for c in closes
    ]
    slope = 0.5  # large positive in price units → high bps
    out = classify_regression_trend(
        source_values=closes,
        slope=slope,
        r_squared=0.9,
        predicted=predicted,
        candles=candles,
        cfg=RegressionConfig(min_slope_norm=2.0, min_r_squared=0.45, baseline_bias_frac=0.55),
        residual_std=0.5,
    )
    assert out["classification"] != "bullish"
    assert out["price_vs_baseline"]["generally_above"] is False
