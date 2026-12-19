"""Unit tests for rental price recording in src/storage.py and src/rental_analyzer.py."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from src.models import ForecastResult, MarketSnapshot, RentalRecord
from src.rental_analyzer import (
    analyze_rent_vs_buy,
    compare_horizons,
    select_effective_daily_rent,
)
from src.storage import Storage


def _make_snapshot_and_forecast(
    goods_id: int = 42530,
    current_price: float = 5500.0,
    floor_90d: float = 4700.0,
    median_90d: float = 5300.0,
) -> tuple[MarketSnapshot, ForecastResult]:
    now = int(time.time())
    snap = MarketSnapshot(
        goods_id=goods_id,
        name_cn="蝴蝶刀（★）",
        sell_min_price=current_price,
        buy_max_price=current_price * 0.96,
        sell_num=200,
        buy_num=30,
        steam_price_cny=current_price * 1.15,
        fetched_at=now,
    )
    daily_floor = [
        round(current_price + (floor_90d - current_price) * (t / 90.0), 2)
        for t in range(1, 91)
    ]
    daily_median = [
        round(current_price + (median_90d - current_price) * (t / 90.0), 2)
        for t in range(1, 91)
    ]
    daily_upper = [round(m * 1.08, 2) for m in daily_median]
    fc = ForecastResult(
        goods_id=goods_id,
        current_price=current_price,
        predicted_floor_90d=daily_floor[-1],
        predicted_median_90d=daily_median[-1],
        predicted_high_90d=daily_upper[-1],
        expected_change_pct=round((median_90d - current_price) / current_price * 100.0, 2),
        downside_risk_pct=round(max(0.0, (current_price - floor_90d) / current_price * 100.0), 2),
        support_level=round(current_price * 0.92, 2),
        confidence="中",
        method_summary="test",
        daily_dates=[f"2026-01-{i:02d}" for i in range(1, 91)],
        daily_floor=daily_floor,
        daily_median=daily_median,
        daily_upper=daily_upper,
    )
    return snap, fc


def test_storage_rental_crud_and_legacy_db_migration(tmp_path: Path) -> None:
    # Create a legacy DB missing the rental_records table first
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.execute(
        """
        CREATE TABLE snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goods_id INTEGER NOT NULL,
            name_cn TEXT NOT NULL,
            sell_min_price REAL NOT NULL,
            buy_max_price REAL NOT NULL,
            sell_num INTEGER NOT NULL,
            buy_num INTEGER NOT NULL,
            steam_price_cny REAL,
            fetched_at INTEGER NOT NULL,
            data_note TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.commit()
    conn.close()

    storage = Storage(db_path=legacy_db, config_path=tmp_path / "cfg.json")
    now = int(time.time())

    # Add two records for 42530 and one for 42961
    rec1 = storage.add_rental_record(
        RentalRecord(
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            daily_rent=4.2,
            short_term_daily_rent=5.0,
            long_term_daily_rent=3.8,
            deposit=5600.0,
            platform="悠悠有品",
            note="旧记录",
            recorded_at=now - 100,
        )
    )
    assert rec1.record_id is not None and rec1.record_id > 0

    rec2 = storage.add_rental_record(
        RentalRecord(
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            daily_rent=3.9,
            long_term_daily_rent=3.5,
            deposit=5500.0,
            platform="网易BUFF",
            note="新记录",
            recorded_at=now,
        )
    )
    rec3 = storage.add_rental_record(
        RentalRecord(
            goods_id=42961,
            item_name_cn="爪子刀（★）",
            daily_rent=3.2,
            recorded_at=now - 50,
        )
    )

    all_recs = storage.get_rental_records()
    assert [r.record_id for r in all_recs] == [rec2.record_id, rec3.record_id, rec1.record_id]

    bfk_recs = storage.get_rental_records(goods_id=42530)
    assert [r.record_id for r in bfk_recs] == [rec2.record_id, rec1.record_id]

    latest = storage.get_latest_rental(42530)
    assert latest is not None and latest.record_id == rec2.record_id
    assert storage.get_latest_rental(999999) is None

    latest_map = storage.get_latest_rental_map()
    assert set(latest_map.keys()) == {42530, 42961}
    assert latest_map[42530].daily_rent == 3.9

    # Update
    updated = RentalRecord(
        record_id=rec2.record_id,
        goods_id=42530,
        item_name_cn="蝴蝶刀（★）",
        daily_rent=3.6,
        short_term_daily_rent=4.5,
        long_term_daily_rent=3.2,
        deposit=5400.0,
        platform="悠悠有品",
        note="已更新",
        recorded_at=now + 10,
    )
    storage.update_rental_record(updated)
    reloaded = storage.get_latest_rental(42530)
    assert reloaded is not None
    assert reloaded.daily_rent == 3.6
    assert reloaded.note == "已更新"

    with pytest.raises(ValueError):
        storage.update_rental_record(
            RentalRecord(goods_id=42530, item_name_cn="x", daily_rent=1.0, recorded_at=now)
        )

    # Delete
    storage.delete_rental_record(rec2.record_id)
    after_del = storage.get_latest_rental(42530)
    assert after_del is not None and after_del.record_id == rec1.record_id


def test_select_effective_daily_rent() -> None:
    now = int(time.time())
    rec = RentalRecord(
        goods_id=42530,
        item_name_cn="蝴蝶刀（★）",
        daily_rent=4.5,
        short_term_daily_rent=6.0,
        long_term_daily_rent=3.6,
        recorded_at=now,
    )
    assert select_effective_daily_rent(rec, 90, use_long_term_rent=True) == 3.6
    assert select_effective_daily_rent(rec, 30, use_long_term_rent=True) == 3.6
    assert select_effective_daily_rent(rec, 90, use_long_term_rent=False) == 4.5
    assert select_effective_daily_rent(rec, 15, use_long_term_rent=True) == 6.0
    assert select_effective_daily_rent(rec, 20, use_long_term_rent=True) == 4.5

    neg_rec = RentalRecord(goods_id=1, item_name_cn="x", daily_rent=-3.0, recorded_at=now)
    assert select_effective_daily_rent(neg_rec, 90) == 0.0


def test_analyze_rent_vs_buy_algebra_and_recommendations() -> None:
    now = int(time.time())
    snap, fc = _make_snapshot_and_forecast(
        current_price=5500.0,
        floor_90d=4700.0,
        median_90d=5300.0,
    )

    # Low rent -> strongly favors renting (建议租赁)
    cheap_rent = RentalRecord(
        goods_id=42530,
        item_name_cn="蝴蝶刀（★）",
        daily_rent=2.5,
        long_term_daily_rent=2.0,
        deposit=5500.0,
        platform="悠悠有品",
        recorded_at=now,
    )
    res_rent = analyze_rent_vs_buy(
        snap, fc, cheap_rent, horizon_days=90, sell_fee_rate=0.025, annual_capital_rate=0.02
    )
    expected_rent = 2.0 * 90 + 5500.0 * 0.02 * (90 / 365.0)
    expected_buy_floor = (5500.0 - 4700.0) + 4700.0 * 0.025 + 5500.0 * 0.02 * (90 / 365.0)
    expected_buy_med = (5500.0 - 5300.0) + 5300.0 * 0.025 + 5500.0 * 0.02 * (90 / 365.0)

    assert res_rent.effective_daily_rent == 2.0
    assert res_rent.total_rent_cost == pytest.approx(expected_rent, abs=0.02)
    assert res_rent.buy_downside_cost == pytest.approx(expected_buy_floor, abs=0.02)
    assert res_rent.buy_median_net_cost == pytest.approx(expected_buy_med, abs=0.02)
    assert res_rent.rent_savings_floor == pytest.approx(expected_buy_floor - expected_rent, abs=0.02)
    assert res_rent.rent_savings_median == pytest.approx(expected_buy_med - expected_rent, abs=0.02)
    assert res_rent.annualized_rent_yield_pct == pytest.approx(2.0 * 365.0 / 5500.0 * 100.0, abs=0.02)
    assert res_rent.recommendation == "建议租赁"
    assert res_rent.recommendation_score >= 40.0
    assert res_rent.breakeven_days_at_floor is not None and res_rent.breakeven_days_at_floor > 0
    assert len(res_rent.daily_cum_rent) == 90
    assert len(res_rent.daily_buy_downside_cost) == 90
    assert len(res_rent.daily_buy_median_cost) == 90
    assert res_rent.daily_cum_rent[-1] == res_rent.total_rent_cost
    assert res_rent.daily_buy_downside_cost[-1] == res_rent.buy_downside_cost
    assert res_rent.daily_buy_median_cost[-1] == res_rent.buy_median_net_cost

    # Verify breakeven_drop_pct algebra
    d = res_rent.breakeven_drop_pct / 100.0
    cap_factor_h = 0.02 * (90.0 / 365.0)
    reconstructed_buy_cost = 5500.0 * (d * (1.0 - 0.025) + 0.025 + cap_factor_h)
    assert reconstructed_buy_cost == pytest.approx(res_rent.total_rent_cost, abs=1.5)

    # Very high rent vs rising market -> favors buying (建议购买)
    snap_up, fc_up = _make_snapshot_and_forecast(
        current_price=5500.0,
        floor_90d=5450.0,
        median_90d=6000.0,
    )
    high_rent = RentalRecord(
        goods_id=42530,
        item_name_cn="蝴蝶刀（★）",
        daily_rent=18.0,
        deposit=5500.0,
        recorded_at=now,
    )
    res_buy = analyze_rent_vs_buy(snap_up, fc_up, high_rent, horizon_days=90)
    assert res_buy.recommendation == "建议购买"
    assert res_buy.recommendation_score <= -40.0
    assert res_buy.rent_savings_floor < 0

    # All 5 recommendation tiers are reachable across a fine rent sweep
    seen_labels = set()
    for step in range(1, 40):
        rent = step * 0.5
        rec = RentalRecord(goods_id=42530, item_name_cn="蝴蝶刀（★）", daily_rent=rent, recorded_at=now)
        res = analyze_rent_vs_buy(snap, fc, rec, horizon_days=90)
        seen_labels.add(res.recommendation)
        assert -100.0 <= res.recommendation_score <= 100.0
    assert seen_labels == {"建议租赁", "偏建议租赁", "租买接近", "偏建议购买", "建议购买"}


def test_rent_vs_buy_edge_cases_and_compare_horizons() -> None:
    now = int(time.time())
    snap, fc = _make_snapshot_and_forecast(current_price=4000.0, floor_90d=3500.0, median_90d=3900.0)
    fc_empty_curves = ForecastResult(
        goods_id=42530,
        current_price=4000.0,
        predicted_floor_90d=3500.0,
        predicted_median_90d=3900.0,
        predicted_high_90d=4300.0,
        expected_change_pct=-2.5,
        downside_risk_pct=12.5,
        support_level=3600.0,
        confidence="低",
        method_summary="empty-curves",
    )

    zero_rent = RentalRecord(goods_id=42530, item_name_cn="x", daily_rent=0.0, deposit=0.0, recorded_at=now)
    res_zero = analyze_rent_vs_buy(snap, fc_empty_curves, zero_rent, horizon_days=120)
    assert res_zero.horizon_days == 90  # clamped to 90 fallback
    assert res_zero.breakeven_days_at_floor is None
    assert res_zero.recommendation_score == 100.0
    assert res_zero.recommendation == "建议租赁"
    assert res_zero.breakeven_drop_pct <= 0.0  # negative breakeven due to resale fee + capital cost

    rec = RentalRecord(
        goods_id=42530,
        item_name_cn="x",
        daily_rent=3.5,
        long_term_daily_rent=3.0,
        recorded_at=now,
    )
    multi = compare_horizons(snap, fc, rec, horizons=(30, 60, 90))
    assert [a.horizon_days for a in multi] == [30, 60, 90]
    assert multi[0].total_rent_cost < multi[1].total_rent_cost < multi[2].total_rent_cost
