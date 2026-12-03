"""Unit tests for src/predictor.py covering rich, moderate, sparse, and degenerate inputs."""

from __future__ import annotations

import math
import time

import pytest

import src.predictor as predictor
from src.models import ForecastResult, MarketSnapshot, PricePoint
from src.predictor import (
    _despike_series,
    _interpolate_daily_grid,
    _resolve_current_price,
    _winsorized_log_returns,
    predict_3m_floor,
)


def _assert_forecast_invariants(res: ForecastResult) -> None:
    assert res.current_price > 0
    assert 0 < res.predicted_floor_90d <= res.predicted_median_90d <= res.predicted_high_90d
    assert 0 < res.support_level <= res.current_price
    assert res.downside_risk_pct >= 0.0
    assert math.isfinite(res.expected_change_pct)
    assert math.isfinite(res.downside_risk_pct)
    assert res.confidence
    assert res.method_summary

    assert len(res.daily_dates) == 90
    assert len(res.daily_floor) == 90
    assert len(res.daily_median) == 90
    assert len(res.daily_upper) == 90

    assert res.daily_floor[-1] == res.predicted_floor_90d
    assert res.daily_median[-1] == res.predicted_median_90d
    assert res.daily_upper[-1] == res.predicted_high_90d

    for i in range(90):
        assert 0 < res.daily_floor[i] <= res.daily_median[i] <= res.daily_upper[i]
        if i > 0:
            assert res.daily_floor[i] <= res.daily_floor[i - 1]


def _make_history_points(prices: list[float], end_ts: int) -> list[PricePoint]:
    n = len(prices)
    return [
        PricePoint(timestamp=end_ts - (n - i) * 86400, price=p, source="buff_history")
        for i, p in enumerate(prices)
    ]


def test_rich_history_upward_downward_and_outlier_despiking() -> None:
    now = int(time.time())
    # 60 days gentle uptrend with an artificial single-day spike
    prices_up = [10000.0 + i * 22.0 + ((-1) ** i) * 60.0 for i in range(60)]
    prices_up[25] = 20000.0  # 1-day outlier spike that should be despiked

    snap_up = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=11350.0,
        buy_max_price=11100.0,
        sell_num=160,
        buy_num=40,
        steam_price_cny=14900.0,
        fetched_at=now,
        history=_make_history_points(prices_up, now),
    )
    res_up = predict_3m_floor(snap_up)
    _assert_forecast_invariants(res_up)
    assert res_up.confidence == "高"
    assert res_up.predicted_floor_90d < res_up.current_price
    # Ensure outlier spike did not blow up the forecast
    assert res_up.predicted_high_90d < 16000.0

    # Deterministic on identical snapshot
    assert predict_3m_floor(snap_up) == res_up

    # Downtrending 50-day series with thin book should yield lower confidence & lower median
    prices_down = [8500.0 - i * 18.0 for i in range(50)]
    snap_down = MarketSnapshot(
        goods_id=42961,
        name_cn="爪子刀（★）",
        sell_min_price=7600.0,
        buy_max_price=6800.0,
        sell_num=10,
        buy_num=1,
        steam_price_cny=9000.0,  # high BUFF/Steam ratio (~0.84) adds downward pressure
        fetched_at=now,
        history=_make_history_points(prices_down, now),
    )
    res_down = predict_3m_floor(snap_down)
    _assert_forecast_invariants(res_down)
    assert res_down.expected_change_pct < 0
    assert res_down.downside_risk_pct > 5.0


def test_moderate_and_sparse_history_regimes() -> None:
    now = int(time.time())

    # Moderate history (15 days)
    prices_mod = [5000.0 + (i % 4) * 35.0 for i in range(15)]
    snap_mod = MarketSnapshot(
        goods_id=43052,
        name_cn="M9 刺刀（★）",
        sell_min_price=5080.0,
        buy_max_price=4920.0,
        sell_num=80,
        buy_num=22,
        steam_price_cny=6700.0,
        fetched_at=now,
        history=_make_history_points(prices_mod, now),
    )
    res_mod = predict_3m_floor(snap_mod)
    _assert_forecast_invariants(res_mod)
    assert res_mod.confidence == "中 (历史样本有限)"

    # Sparse history (0 history days, only live orderbook + Steam)
    snap_sparse = MarketSnapshot(
        goods_id=759326,
        name_cn="锯齿爪刀（★）",
        sell_min_price=3200.0,
        buy_max_price=3020.0,
        sell_num=95,
        buy_num=18,
        steam_price_cny=4200.0,
        fetched_at=now,
        history=[],
        recent_trades=[],
    )
    res_sparse = predict_3m_floor(snap_sparse)
    _assert_forecast_invariants(res_sparse)
    assert res_sparse.confidence == "低 (仅实时盘口与Steam锚定)"

    # Sparse history with recent trades
    snap_trades = MarketSnapshot(
        goods_id=759326,
        name_cn="锯齿爪刀（★）",
        sell_min_price=3200.0,
        buy_max_price=3020.0,
        sell_num=95,
        buy_num=18,
        steam_price_cny=4200.0,
        fetched_at=now,
        history=[],
        recent_trades=[
            PricePoint(timestamp=now - 3600, price=3180.0, source="buff_trade"),
            PricePoint(timestamp=now - 2400, price=3150.0, source="buff_trade"),
            PricePoint(timestamp=now - 1200, price=3190.0, source="buff_trade"),
        ],
    )
    res_trades = predict_3m_floor(snap_trades)
    _assert_forecast_invariants(res_trades)
    assert res_trades.confidence == "低 (仅实时盘口与近期成交)"


def test_degenerate_and_edge_cases() -> None:
    now = int(time.time())

    # Completely empty/zero snapshot falls back to 1.0 cleanly
    snap_empty = MarketSnapshot(
        goods_id=1,
        name_cn="测试饰品",
        sell_min_price=0.0,
        buy_max_price=0.0,
        sell_num=0,
        buy_num=0,
        steam_price_cny=None,
        fetched_at=0,
    )
    res_empty = predict_3m_floor(snap_empty)
    _assert_forecast_invariants(res_empty)
    assert res_empty.current_price == 1.0
    assert res_empty.confidence == "低 (数据不足)"

    # Steam fallback when sell_min_price & buy_max_price are 0
    snap_steam_only = MarketSnapshot(
        goods_id=2,
        name_cn="Steam锚定测试",
        sell_min_price=0.0,
        buy_max_price=0.0,
        sell_num=0,
        buy_num=0,
        steam_price_cny=1000.0,
        fetched_at=now,
    )
    assert _resolve_current_price(snap_steam_only) == 720.0
    _assert_forecast_invariants(predict_3m_floor(snap_steam_only))

    # Crossed order book & corrupt ancient timestamp (millisecond + 1000 days old)
    snap_crossed = MarketSnapshot(
        goods_id=3,
        name_cn="倒挂盘口测试",
        sell_min_price=2000.0,
        buy_max_price=2100.0,
        sell_num=5,
        buy_num=5,
        steam_price_cny=2500.0,
        fetched_at=now * 1000,
        history=[PricePoint(timestamp=(now - 1000 * 86400) * 1000, price=1800.0)],
    )
    _assert_forecast_invariants(predict_3m_floor(snap_crossed))


def test_helper_functions_and_pure_python_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    despiked = _despike_series([100.0, 102.0, 250.0, 101.0, 99.0])
    assert despiked[2] == pytest.approx(101.5)

    # _interpolate_daily_grid caps span at 180 days
    grid = _interpolate_daily_grid([(100, 1000.0), (1000, 2000.0)])
    assert len(grid) <= 181

    rets = _winsorized_log_returns([(1, 100.0), (2, 101.0), (3, 102.0), (4, 101.5), (5, 103.0), (6, 200.0)])
    assert len(rets) == 5
    assert max(rets) < 0.5  # outlier return clipped

    # Pure-Python Monte Carlo fallback when numpy is absent
    monkeypatch.setattr(predictor, "np", None)
    now = int(time.time())
    snap = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=11200.0,
        buy_max_price=10850.0,
        sell_num=120,
        buy_num=40,
        steam_price_cny=14500.0,
        fetched_at=now,
        history=_make_history_points([11000.0 + i * 5.0 for i in range(30)], now),
    )
    res_py = predict_3m_floor(snap)
    _assert_forecast_invariants(res_py)
