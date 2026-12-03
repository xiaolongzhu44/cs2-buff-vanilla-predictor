"""Unit tests for src/storage.py."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from src.models import ItemInfo, MarketSnapshot, PricePoint
from src.storage import Storage


def test_config_defaults_and_cookie_persistence(tmp_storage: Storage, tmp_path: Path) -> None:
    cfg = tmp_storage.load_config()
    assert cfg["buff_cookie"] == ""
    assert cfg["refresh_interval_sec"] == 60

    tmp_storage.set_buff_cookie("  session=abc123; Device-Id=xyz  ")
    assert tmp_storage.get_buff_cookie() == "session=abc123; Device-Id=xyz"

    # Corrupt JSON gracefully falls back to defaults
    tmp_storage.config_path.write_text("{not valid json", encoding="utf-8")
    assert tmp_storage.get_buff_cookie() == ""


def test_save_and_query_snapshots_and_price_points(tmp_storage: Storage) -> None:
    now = int(time.time())
    snap1 = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=11200.0,
        buy_max_price=10800.0,
        sell_num=120,
        buy_num=45,
        steam_price_cny=14500.0,
        fetched_at=now - 3600,
        history=[
            PricePoint(timestamp=now - 10 * 86400, price=11000.0, source="buff_history"),
            PricePoint(timestamp=now - 120 * 86400, price=9900.0, source="buff_history"),  # outside 90d
            PricePoint(timestamp=now - 5 * 86400, price=-5.0, source="buff_history"),  # invalid price
        ],
        recent_trades=[
            PricePoint(timestamp=now - 1800, price=11150.0, source="buff_trade"),
        ],
        data_note="test-1",
    )
    snap2 = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=11350.0,
        buy_max_price=10900.0,
        sell_num=115,
        buy_num=48,
        steam_price_cny=14600.0,
        fetched_at=now,
        data_note="test-2",
    )

    tmp_storage.save_snapshot(snap1)
    tmp_storage.save_snapshot(snap2)

    latest = tmp_storage.get_latest_snapshot(42530)
    assert latest is not None
    assert latest.sell_min_price == 11350.0
    assert latest.data_note == "test-2"
    assert tmp_storage.get_latest_snapshot(999999) is None

    # Accumulated history within 90d excludes the 120d point and negative point
    hist_90 = tmp_storage.get_accumulated_history(42530, days=90)
    timestamps = [p.timestamp for p in hist_90]
    assert timestamps == sorted(timestamps)
    assert (now - 120 * 86400) not in timestamps
    assert all(p.price > 0 for p in hist_90)
    assert len(hist_90) == 4  # 1 history + 1 trade + 2 snapshots

    # Filter by source
    trade_only = tmp_storage.get_accumulated_history(42530, days=90, sources=("buff_trade",))
    assert len(trade_only) == 1
    assert trade_only[0].price == 11150.0

    # Snapshot history returned oldest-to-newest
    snaps = tmp_storage.get_snapshot_history(42530, limit=10)
    assert [s.fetched_at for s in snaps] == [now - 3600, now]


def test_save_price_points_dedup_and_validation(tmp_storage: Storage) -> None:
    now = int(time.time())
    tmp_storage.save_price_points(
        42961,
        [
            PricePoint(timestamp=now - 100, price=7000.0, source="buff_history"),
            PricePoint(timestamp=now - 100, price=7050.0, source="buff_history"),  # replaces
            PricePoint(timestamp=0, price=7100.0, source="buff_history"),  # ignored
            PricePoint(timestamp=now - 50, price=0.0, source="buff_history"),  # ignored
        ],
    )
    pts = tmp_storage.get_accumulated_history(42961, days=30)
    assert len(pts) == 1
    assert pts[0].price == 7050.0


def test_watchlist_crud_and_ordering(tmp_storage: Storage) -> None:
    bfk = ItemInfo(42530, "蝴蝶刀（★）", "★ Butterfly Knife", "匕首", True)
    kara = ItemInfo(42961, "爪子刀（★）", "★ Karambit", "匕首", True)
    ak = ItemInfo(33952, "AK-47 | 红线 (久经沙场)", "AK-47 | Redline (Field-Tested)", "步枪", False)

    seeded = tmp_storage.seed_watchlist_if_empty([bfk, kara])
    assert [i.goods_id for i in seeded] == [42530, 42961]

    # Seeding when non-empty does not overwrite existing list
    seeded_again = tmp_storage.seed_watchlist_if_empty([ak])
    assert [i.goods_id for i in seeded_again] == [42530, 42961]

    tmp_storage.add_to_watchlist(ak)
    wl = tmp_storage.get_watchlist()
    assert len(wl) == 3
    # Vanilla items sort before non-vanilla
    assert wl[0].is_vanilla is True
    assert wl[-1].goods_id == 33952

    tmp_storage.remove_from_watchlist(42961)
    assert [i.goods_id for i in tmp_storage.get_watchlist()] == [42530, 33952]


def test_storage_thread_safety(tmp_storage: Storage) -> None:
    now = int(time.time())
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            snap = MarketSnapshot(
                goods_id=42530,
                name_cn="蝴蝶刀（★）",
                sell_min_price=11000.0 + idx,
                buy_max_price=10500.0,
                sell_num=100,
                buy_num=40,
                steam_price_cny=14000.0,
                fetched_at=now + idx,
            )
            tmp_storage.save_snapshot(snap)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert len(tmp_storage.get_snapshot_history(42530, limit=20)) == 8


def test_storage_skips_non_live_snapshots_and_records_source(tmp_storage: Storage) -> None:
    now = int(time.time())
    live_snap = MarketSnapshot(
        goods_id=42961,
        name_cn="爪子刀（★）",
        sell_min_price=4450.0,
        buy_max_price=0.0,
        sell_num=12,
        buy_num=0,
        steam_price_cny=5200.0,
        fetched_at=now - 60,
        is_live=True,
        price_source="waxpeer_live",
    )
    cached_snap = MarketSnapshot(
        goods_id=42961,
        name_cn="爪子刀（★）",
        sell_min_price=4450.0,
        buy_max_price=0.0,
        sell_num=12,
        buy_num=0,
        steam_price_cny=5200.0,
        fetched_at=now,
        is_live=False,
        price_source="sqlite_cache",
    )
    tmp_storage.save_snapshot(live_snap)
    tmp_storage.save_snapshot(cached_snap)

    history = tmp_storage.get_snapshot_history(42961, limit=10)
    assert len(history) == 1
    assert history[0].price_source == "waxpeer_live"
    assert history[0].fetched_at == now - 60
