"""Unit and integration tests for src/webview_app.py BridgeApi and local loopback HTTP server."""

from __future__ import annotations

import csv
from pathlib import Path
import time
from unittest.mock import MagicMock

import requests

from src.image_cache import ImageCache
from src.models import MarketSnapshot, PositionRecord, PricePoint, RentalRecord
from src.storage import Storage
from src.webview_app import BridgeApi, start_local_server


def _make_bridge(tmp_storage: Storage, tmp_path: Path) -> BridgeApi:
    now = int(time.time())
    snap = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=6750.0,
        buy_max_price=6550.0,
        sell_num=260,
        buy_num=35,
        steam_price_cny=6800.0,
        fetched_at=now,
        history=[
            PricePoint(timestamp=now - 6 * 86400, price=6300.0, source="buff_history"),
            PricePoint(timestamp=now - 2 * 86400, price=6600.0, source="buff_history"),
        ],
        is_live=True,
        price_source="buff_live",
    )
    tmp_storage.save_snapshot(snap)

    mock_buff = MagicMock()
    mock_buff.get_rate_limit_status.return_value = {
        "status": "正常",
        "requests": 1,
        "has_cookie": False,
        "min_interval_sec": 0.5,
        "last_price_source": "buff_live",
        "last_live_at": now,
        "last_live_error": "",
    }
    mock_buff.fetch_market_snapshot.return_value = snap

    mock_rental = MagicMock()
    mock_rental.fetch_live_rental.return_value = (
        RentalRecord(
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            daily_rent=4.8,
            short_term_daily_rent=5.0,
            long_term_daily_rent=4.8,
            deposit=7200.0,
            platform="网易BUFF",
            recorded_at=now,
            is_live=True,
        ),
        "已实时获取网易BUFF出租行情",
    )

    img_cache = ImageCache(cache_dir=tmp_path / "img_cache")
    return BridgeApi(
        storage=tmp_storage,
        buff_client=mock_buff,
        rental_client=mock_rental,
        image_cache=img_cache,
    )


def test_bridge_api_crud_catalog_and_csv(tmp_storage: Storage, tmp_path: Path) -> None:
    bridge = _make_bridge(tmp_storage, tmp_path)

    boot = bridge.get_bootstrap()
    assert boot["ok"] is True
    assert boot["theme"] == "dark"
    assert boot["sell_fee_rate"] == 0.015
    assert boot["horizon_days"] == 90
    assert len(boot["items"]) == 20

    # Theme & prefs persistence
    assert bridge.set_theme("light")["theme"] == "light"
    assert tmp_storage.get_theme() == "light"
    prefs_res = bridge.save_analysis_prefs(60, 0.02, False, 30)
    assert prefs_res["ok"] is True and prefs_res["horizon_days"] == 60

    # Catalog filters & search across 3,427 SKUs
    filters = bridge.get_catalog_filters()
    assert filters["ok"] is True
    assert len(filters["knives"]) == 20
    assert "渐变大理石" in filters["all_finishes"]

    all_cat = bridge.search_catalog(limit=20)
    assert all_cat["ok"] is True
    assert all_cat["total"] >= 3427
    assert len(all_cat["items"]) == 20
    # Page 1 must present the 20 pre-bundled Vanilla knives first
    assert all(it["is_vanilla"] for it in all_cat["items"])

    filtered_cat = bridge.search_catalog(
        query="",
        knife_cn="蝴蝶刀",
        finish_cn="渐变大理石",
        wear_cn="崭新出厂",
        stattrak="normal",
    )
    assert filtered_cat["ok"] is True
    assert filtered_cat["total"] == 1
    assert filtered_cat["items"][0]["icon_url"].startswith("/api/icon/")

    # Refresh item
    ref = bridge.refresh_item(42530)
    assert ref["ok"] is True
    assert ref["item"]["goods_id"] == 42530

    # Rental live fetch + CRUD
    live_r = bridge.fetch_live_rental(42530)
    assert live_r["ok"] is True and live_r["rental"]["daily_rent"] == 4.8

    saved_r = bridge.save_rental_record(
        {
            "goods_id": 42530,
            "daily_rent": 4.5,
            "long_term_daily_rent": 4.2,
            "deposit": 7000.0,
            "platform": "悠悠有品",
            "note": "bridge-test",
        }
    )
    assert saved_r["ok"] is True
    assert saved_r["item"]["rent_analysis"] is not None
    assert "30" in saved_r["item"]["rent_horizons"]
    rid = saved_r["record"]["record_id"]
    assert len(bridge.get_rental_records(42530)["records"]) >= 1
    assert bridge.delete_rental_record(rid)["ok"] is True

    # Position CRUD
    saved_p = bridge.save_position(
        {
            "goods_id": 42530,
            "buy_price": 6500.0,
            "quantity": 1,
            "bought_at": "2026-12-15",
            "platform": "网易BUFF",
            "sell_fee_rate": 0.015,
            "withdraw_fee_rate": 0.01,
            "stop_loss_pct": 0.12,
        }
    )
    assert saved_p["ok"] is True
    assert saved_p["item"]["position_analysis"] is not None
    pos_list = bridge.get_positions()
    assert pos_list["ok"] is True and len(pos_list["positions"]) == 1
    pid = saved_p["position"]["position_id"]

    # CSV export
    csv_file = tmp_path / "bridge_export.csv"
    exp = bridge.export_csv(horizon_days=90, sell_fee_rate=0.015, use_long_term_rent=True, filepath=str(csv_file))
    assert exp["ok"] is True and csv_file.is_file()
    with csv_file.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert "BUFF保本价(¥)" in rows[0]
    assert "RMB回本价(¥)" in rows[0]

    assert bridge.delete_position(pid)["ok"] is True


def test_loopback_http_server_serves_web_and_webp_icons(tmp_storage: Storage, tmp_path: Path) -> None:
    bridge = _make_bridge(tmp_storage, tmp_path)
    server, port = start_local_server(bridge)
    try:
        r_html = requests.get(f"http://127.0.0.1:{port}/index.html", timeout=5)
        assert r_html.status_code == 200
        assert "text/html" in r_html.headers.get("Content-Type", "")
        assert "BUFF Lens" in r_html.text

        r_icon = requests.get(f"http://127.0.0.1:{port}/api/icon/42530", timeout=5)
        assert r_icon.status_code == 200
        assert r_icon.headers.get("Content-Type") == "image/webp"
        assert len(r_icon.content) > 100
        assert "max-age=86400" in r_icon.headers.get("Cache-Control", "")

        r_bad = requests.get(f"http://127.0.0.1:{port}/api/icon/notanid", timeout=5)
        assert r_bad.status_code == 400
    finally:
        server.shutdown()
        server.server_close()
