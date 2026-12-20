"""Unit tests for position SQLite persistence and src/position_analyzer.py."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from src.models import ForecastResult, MarketSnapshot, PositionRecord, PricePoint
from src.position_analyzer import (
    analyze_position,
    compute_breakeven_prices,
    compute_net_proceeds,
)
from src.storage import Storage


def _make_forecast(
    goods_id: int = 42530,
    current_price: float = 6500.0,
    support_level: float = 6200.0,
    floor_90d: float = 5600.0,
) -> ForecastResult:
    return ForecastResult(
        goods_id=goods_id,
        current_price=current_price,
        predicted_floor_90d=floor_90d,
        predicted_median_90d=current_price * 0.98,
        predicted_high_90d=current_price * 1.09,
        expected_change_pct=-2.0,
        downside_risk_pct=round((current_price - floor_90d) / current_price * 100.0, 2),
        support_level=support_level,
        confidence="中",
        method_summary="test",
        daily_dates=[f"2026-12-{min(31, i):02d}" for i in range(1, 91)],
        daily_floor=[floor_90d] * 90,
        daily_median=[current_price * 0.98] * 90,
        daily_upper=[current_price * 1.09] * 90,
    )


def test_storage_positions_crud_and_legacy_migration(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy_pos.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.execute(
        """
        CREATE TABLE rental_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goods_id INTEGER NOT NULL,
            item_name_cn TEXT NOT NULL,
            daily_rent REAL NOT NULL,
            short_term_daily_rent REAL,
            long_term_daily_rent REAL,
            deposit REAL NOT NULL DEFAULT 0.0,
            platform TEXT NOT NULL DEFAULT '悠悠有品',
            note TEXT NOT NULL DEFAULT '',
            recorded_at INTEGER NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    storage = Storage(db_path=legacy_db, config_path=tmp_path / "cfg.json")
    now = int(time.time())

    # Legacy rental_records table should now have is_live & source_detail columns
    c2 = sqlite3.connect(str(legacy_db))
    cols = {r[1] for r in c2.execute("PRAGMA table_info(rental_records)").fetchall()}
    c2.close()
    assert {"is_live", "source_detail"}.issubset(cols)

    p1 = storage.add_position(
        PositionRecord(
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            buy_price=6400.0,
            bought_at=now - 10 * 86400,
            quantity=1,
            note="first",
        )
    )
    assert p1.position_id is not None and p1.position_id > 0

    p2 = storage.add_position(
        PositionRecord(
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            buy_price=6550.0,
            bought_at=now,
            quantity=2,
            note="newer",
        )
    )
    p3 = storage.add_position(
        PositionRecord(
            goods_id=42961,
            item_name_cn="爪子刀（★）",
            buy_price=5400.0,
            bought_at=now - 86400,
        )
    )

    all_pos = storage.get_positions()
    assert [p.position_id for p in all_pos] == [p2.position_id, p3.position_id, p1.position_id]

    latest_bfk = storage.get_position_by_goods_id(42530)
    assert latest_bfk is not None and latest_bfk.position_id == p2.position_id
    assert storage.get_position_by_goods_id(999999) is None

    pos_map = storage.get_active_position_map()
    assert set(pos_map.keys()) == {42530, 42961}
    assert pos_map[42530].quantity == 2

    # Update & delete
    storage.update_position(
        PositionRecord(
            position_id=p2.position_id,
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            buy_price=6500.0,
            bought_at=now,
            quantity=2,
            note="updated",
        )
    )
    assert storage.get_position_by_goods_id(42530).buy_price == 6500.0  # type: ignore[union-attr]

    with pytest.raises(ValueError):
        storage.update_position(
            PositionRecord(goods_id=42530, item_name_cn="x", buy_price=100.0, bought_at=now)
        )

    storage.delete_position(p2.position_id)  # type: ignore[arg-type]
    assert storage.get_position_by_goods_id(42530).position_id == p1.position_id  # type: ignore[union-attr]


def test_buff_fee_breakeven_math_to_the_penny() -> None:
    # Standard item >= ¥198: 1.5% sell fee + 1.0% withdraw fee
    buff_be, rmb_be = compute_breakeven_prices(5000.0, sell_fee_rate=0.015, withdraw_fee_rate=0.01)
    assert buff_be == pytest.approx(5000.0 / 0.985, abs=0.005)
    assert rmb_be == pytest.approx((5000.0 / 0.99) / 0.985, abs=0.005)
    bal, net_rmb = compute_net_proceeds(rmb_be, quantity=1, sell_fee_rate=0.015, withdraw_fee_rate=0.01)
    assert net_rmb == pytest.approx(5000.0, abs=0.01)
    assert bal > 5000.0

    # Cheap item < ¥198: ¥2.00 min withdrawal fee dominates
    _, cheap_rmb_be = compute_breakeven_prices(100.0, sell_fee_rate=0.015, withdraw_fee_rate=0.01)
    assert cheap_rmb_be == pytest.approx(102.0 / 0.985, abs=0.005)
    _, cheap_net = compute_net_proceeds(cheap_rmb_be, quantity=1, sell_fee_rate=0.015, withdraw_fee_rate=0.01)
    assert cheap_net == pytest.approx(100.0, abs=0.01)

    # Zero withdraw fee -> buff_be == rmb_be
    b0, r0 = compute_breakeven_prices(1000.0, sell_fee_rate=0.015, withdraw_fee_rate=0.0)
    assert b0 == pytest.approx(r0, abs=1e-6)


def test_analyze_position_rising_vs_falling_and_sparse_cases() -> None:
    now = int(time.time())

    # 1. Rising / profitable position -> must hold, never panic stop-loss
    rising_hist = [
        PricePoint(timestamp=now - (10 - i) * 86400, price=6000.0 + i * 70.0)
        for i in range(10)
    ]
    snap_up = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=6700.0,
        buy_max_price=6550.0,
        sell_num=220,
        buy_num=35,
        steam_price_cny=7500.0,
        fetched_at=now,
        history=rising_hist,
    )
    pos_win = PositionRecord(
        goods_id=42530,
        item_name_cn="蝴蝶刀（★）",
        buy_price=6000.0,
        bought_at=now - 10 * 86400,
        quantity=2,
    )
    res_up = analyze_position(pos_win, snap_up, _make_forecast(current_price=6700.0, support_level=6350.0))
    assert res_up.action_signal in ("上涨持有", "浮盈持有")
    assert res_up.unrealized_pnl_cny > 0
    assert res_up.needed_gain_to_rmb_breakeven_pct == 0.0
    assert res_up.risk_score < 30.0
    # Quantity=2 scales proceeds & PnL properly while keeping breakeven per-unit
    assert res_up.net_proceeds_sell_min > 12000.0
    assert res_up.net_proceeds_buy_max > 11800.0
    assert res_up.buff_breakeven_price < res_up.rmb_breakeven_price < 6300.0

    # 2. Trailing stop activation when post-buy peak exceeded +5%
    peak_hist = [
        PricePoint(timestamp=now - 5 * 86400, price=6100.0),
        PricePoint(timestamp=now - 4 * 86400, price=6800.0),  # +13.3% above 6000 buy
        PricePoint(timestamp=now - 3 * 86400, price=6600.0),
        PricePoint(timestamp=now - 2 * 86400, price=6400.0),
        PricePoint(timestamp=now - 1 * 86400, price=6200.0),
    ]
    snap_trail = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=6050.0,
        buy_max_price=5850.0,
        sell_num=150,
        buy_num=20,
        steam_price_cny=6800.0,
        fetched_at=now,
        history=peak_hist,
    )
    res_trail = analyze_position(pos_win, snap_trail, _make_forecast(current_price=6050.0, support_level=5900.0))
    assert res_trail.peak_price_since_buy == 6800.0
    assert res_trail.stop_loss_price > 6000.0 * (1.0 - 0.12)

    # 3. Sharp falling & breached stop-loss -> urgent stop-loss signal
    falling_hist = [
        PricePoint(timestamp=now - (8 - i) * 86400, price=6600.0 - i * 160.0)
        for i in range(8)
    ]
    snap_down = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=5300.0,
        buy_max_price=5000.0,
        sell_num=80,
        buy_num=6,
        steam_price_cny=6000.0,
        fetched_at=now,
        history=falling_hist,
    )
    pos_loss = PositionRecord(
        goods_id=42530,
        item_name_cn="蝴蝶刀（★）",
        buy_price=6500.0,
        bought_at=now - 8 * 86400,
        stop_loss_pct=0.12,
    )
    res_down = analyze_position(
        pos_loss,
        snap_down,
        _make_forecast(current_price=5300.0, support_level=5500.0, floor_90d=4500.0),
    )
    assert res_down.action_signal in ("建议立即止损", "建议减仓止损")
    assert res_down.risk_score >= 55.0
    assert res_down.consecutive_down_days >= 3
    assert res_down.unrealized_pnl_cny < 0
    assert res_down.needed_gain_to_rmb_breakeven_pct > 20.0
    assert res_down.history_dates and len(res_down.history_dates) == len(res_down.history_prices)

    # 4. Sparse history (only 1 live point) -> explicit caveat in summary_text
    snap_sparse = MarketSnapshot(
        goods_id=42961,
        name_cn="爪子刀（★）",
        sell_min_price=5350.0,
        buy_max_price=5150.0,
        sell_num=50,
        buy_num=10,
        steam_price_cny=6000.0,
        fetched_at=now,
        history=[],
    )
    res_sparse = analyze_position(
        PositionRecord(goods_id=42961, item_name_cn="爪子刀（★）", buy_price=5500.0, bought_at=now),
        snap_sparse,
        _make_forecast(goods_id=42961, current_price=5350.0, support_level=5100.0),
    )
    assert "样本" in res_sparse.summary_text
    assert res_sparse.trend_status == "数据积累中"
