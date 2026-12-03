"""Unit and integration tests for src/buff_client.py."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
import requests

from src.buff_client import (
    BuffAPIError,
    BuffClient,
    BuffRateLimitError,
    extract_goods_id,
)
from src.predictor import predict_3m_floor
from src.storage import Storage


class FakeResponse:
    """Minimal requests.Response stand-in for deterministic BuffClient unit tests."""

    def __init__(
        self,
        json_data: Any = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        text: str | None = None,
    ) -> None:
        self._json_data = json_data
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text if text is not None else (json.dumps(json_data) if json_data is not None else "")

    def json(self) -> Any:
        if isinstance(self._json_data, Exception):
            raise self._json_data
        return self._json_data


class FakeSession:
    """Queued fake requests.Session recording outgoing requests."""

    def __init__(self, handler: Any) -> None:
        self.headers: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, Any] | None, dict[str, str] | None]] = []
        self._handler = handler

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> FakeResponse:
        self.calls.append((url, params, headers))
        return self._handler(url, params, headers)


def _make_goods_info_payload(goods_id: int = 42530, sell_min: str = "11200", buy_max: str = "10850") -> dict[str, Any]:
    return {
        "code": "OK",
        "data": {
            "id": goods_id,
            "name": "蝴蝶刀（★）",
            "short_name": "蝴蝶刀（★）",
            "market_hash_name": "★ Butterfly Knife",
            "sell_min_price": sell_min,
            "buy_max_price": buy_max,
            "sell_num": 152,
            "buy_num": 38,
            "quick_price": "11050",
            "goods_info": {
                "icon_url": "https://example.com/bfk.png",
                "steam_price_cny": "14800.5",
                "info": {
                    "tags": {
                        "type": {"localized_name": "匕首"},
                        "exterior": {"internal_name": "wearcategoryna", "localized_name": "无涂装"},
                    }
                },
            },
        },
    }


def test_extract_goods_id() -> None:
    assert extract_goods_id("42530") == 42530
    assert extract_goods_id("https://buff.163.com/goods/42961?from=market#tab=selling") == 42961
    assert extract_goods_id("https://buff.163.com/api/market/goods/info?game=csgo&goods_id=43052") == 43052
    assert extract_goods_id("0") is None
    assert extract_goods_id("蝴蝶刀") is None


def test_parse_helpers() -> None:
    info = BuffClient.parse_item_info(_make_goods_info_payload()["data"])
    assert info.goods_id == 42530
    assert info.name_cn == "蝴蝶刀（★）"
    assert info.name_en == "★ Butterfly Knife"
    assert info.category == "匕首"
    assert info.is_vanilla is True
    assert info.icon_url == "https://example.com/bfk.png"

    hist = BuffClient.parse_price_history(
        {
            "code": "OK",
            "data": {
                "price_history": [
                    [1700086400000, "11200.5"],
                    [1700000000, 11000],
                    {"timestamp": 1700172800000, "price": "11400"},
                    [0, 100],
                    [1700200000, -1],
                ]
            },
        }
    )
    assert [p.timestamp for p in hist] == [1700000000, 1700086400, 1700172800]
    assert [p.price for p in hist] == [11000.0, 11200.5, 11400.0]

    trades = BuffClient.parse_bill_orders(
        {
            "code": "OK",
            "data": {
                "items": [
                    {"price": "11100", "transact_time": 1700000200},
                    {"price": "11050", "created_at": 1700000100},
                ]
            },
        }
    )
    assert [t.price for t in trades] == [11050.0, 11100.0]

    ob = BuffClient.parse_orderbook_summary(
        {"code": "OK", "data": {"items": [{"price": "11200", "lowest_bargain_price": "11000"}, {"price": "11300"}]}},
        {"code": "OK", "data": {"items": [{"price": "10850", "num": 2}, {"price": "10800", "num": 3}]}},
    )
    assert ob["top_sell_avg"] == 11250.0
    assert ob["lowest_bargain_price"] == 11000.0
    assert ob["top_buy_max"] == 10850.0
    assert ob["top_buy_qty"] == 5


def test_public_snapshot_caching_and_sqlite_accumulation(tmp_storage: Storage) -> None:
    call_paths: list[str] = []

    def handler(url: str, params: dict[str, Any] | None, headers: dict[str, str] | None) -> FakeResponse:
        call_paths.append(url)
        if url.endswith("/api/market/goods/info"):
            return FakeResponse(_make_goods_info_payload())
        if url.endswith("/api/market/goods/sell_order"):
            return FakeResponse({"code": "OK", "data": {"items": [{"price": "11200", "lowest_bargain_price": "11000"}]}})
        if url.endswith("/api/market/goods/buy_order"):
            return FakeResponse({"code": "OK", "data": {"items": [{"price": "10850", "num": 3}]}})
        raise AssertionError(f"Unexpected URL without cookie: {url}")

    session = FakeSession(handler)
    client = BuffClient(
        storage=tmp_storage,
        session=session,  # type: ignore[arg-type]
        min_interval_sec=0.0,
        backoff_base_sec=0.0,
        snapshot_cache_ttl_sec=60.0,
    )

    snap1 = client.fetch_market_snapshot(42530, include_orderbook=True)
    assert snap1.sell_min_price == 11200.0
    assert snap1.buy_max_price == 10850.0
    assert snap1.steam_price_cny == 14800.5
    assert "公开接口模式" in snap1.data_note
    assert len(snap1.history) == 1  # newly saved snapshot point
    assert len(call_paths) == 3

    # Cached call should not trigger network requests
    snap_cached = client.fetch_market_snapshot(42530, include_orderbook=True)
    assert snap_cached.sell_min_price == 11200.0
    assert len(call_paths) == 3

    # Force refresh hits network again and retrieves accumulated SQLite history
    snap2 = client.fetch_market_snapshot(42530, include_orderbook=False, force_refresh=True)
    assert len(call_paths) == 4
    assert len(snap2.history) >= 1


def test_rate_limit_retries_and_cookie_expiry_fallback(tmp_storage: Storage) -> None:
    attempts = {"info": 0}

    def retry_handler(url: str, params: dict[str, Any] | None, headers: dict[str, str] | None) -> FakeResponse:
        if url.endswith("/api/market/goods/info"):
            attempts["info"] += 1
            if attempts["info"] == 1:
                return FakeResponse(status_code=429, headers={"Retry-After": "0"})
            if attempts["info"] == 2:
                return FakeResponse({"code": "Too Many Requests", "msg": "slow down"})
            return FakeResponse(_make_goods_info_payload())
        if url.endswith("/api/market/goods/price_history/buff"):
            return FakeResponse({"code": "Login Required", "msg": "请先登录"})
        if url.endswith("/api/market/goods/bill_order"):
            return FakeResponse({"code": "Login Required", "msg": "请先登录"})
        return FakeResponse({"code": "OK", "data": {"items": []}})

    client = BuffClient(
        storage=tmp_storage,
        cookie="session=expired",
        session=FakeSession(retry_handler),  # type: ignore[arg-type]
        min_interval_sec=0.0,
        max_retries=3,
        backoff_base_sec=0.0,
    )
    snap = client.fetch_market_snapshot(42530, include_orderbook=False)
    assert attempts["info"] == 3
    assert "Cookie已失效" in snap.data_note
    assert client.get_rate_limit_status()["has_cookie"] is True

    # Exhausted 429 retries must raise BuffRateLimitError (subclass of BuffAPIError)
    def always_429(url: str, params: dict[str, Any] | None, headers: dict[str, str] | None) -> FakeResponse:
        return FakeResponse(status_code=429, headers={"Retry-After": "0"})

    failing_client = BuffClient(
        session=FakeSession(always_429),  # type: ignore[arg-type]
        min_interval_sec=0.0,
        max_retries=2,
        backoff_base_sec=0.0,
    )
    with pytest.raises(BuffRateLimitError):
        failing_client.fetch_item_info(42530)

    # Network exceptions retry and eventually raise BuffAPIError
    def network_err(url: str, params: dict[str, Any] | None, headers: dict[str, str] | None) -> FakeResponse:
        raise requests.ConnectionError("timeout")

    err_client = BuffClient(
        session=FakeSession(network_err),  # type: ignore[arg-type]
        min_interval_sec=0.0,
        max_retries=2,
        backoff_base_sec=0.0,
    )
    with pytest.raises(BuffAPIError):
        err_client.fetch_item_info(42530)


def test_authenticated_history_and_search_items_with_local_index(tmp_storage: Storage) -> None:
    now = int(time.time())
    index_file: Path = tmp_storage.db_path.parent / "cs2_marketplaceids.json"
    index_file.write_text(
        json.dumps(
            {
                "items": {
                    "AK-47 | Redline (Field-Tested)": {"buff163_goods_id": 33952},
                    "AWP | Asiimov (Field-Tested)": {"buff163_goods_id": 34057},
                }
            }
        ),
        encoding="utf-8",
    )

    def handler(url: str, params: dict[str, Any] | None, headers: dict[str, str] | None) -> FakeResponse:
        if url.endswith("/api/market/goods/info"):
            gid = int((params or {}).get("goods_id", 42530))
            if gid == 33952:
                return FakeResponse(
                    {
                        "code": "OK",
                        "data": {
                            "id": 33952,
                            "name": "AK-47 | 红线 (久经沙场)",
                            "market_hash_name": "AK-47 | Redline (Field-Tested)",
                            "sell_min_price": "155.0",
                            "buy_max_price": "148.0",
                            "sell_num": 500,
                            "buy_num": 120,
                            "goods_info": {"info": {"tags": {"type": {"localized_name": "步枪"}}}},
                        },
                    }
                )
            return FakeResponse(_make_goods_info_payload(gid))
        if url.endswith("/api/market/goods/price_history/buff"):
            return FakeResponse(
                {
                    "code": "OK",
                    "data": {"price_history": [[(now - 2 * 86400) * 1000, "11000"], [(now - 86400) * 1000, "11150"]]},
                }
            )
        if url.endswith("/api/market/goods/bill_order"):
            return FakeResponse(
                {"code": "OK", "data": {"items": [{"price": "11180", "transact_time": now - 600}]}}
            )
        if url.endswith("/api/market/goods"):
            return FakeResponse({"code": "OK", "data": {"items": []}})
        return FakeResponse({"code": "OK", "data": {"items": []}})

    client = BuffClient(
        storage=tmp_storage,
        cookie="session=valid_mock",
        session=FakeSession(handler),  # type: ignore[arg-type]
        min_interval_sec=0.0,
        backoff_base_sec=0.0,
    )
    snap = client.fetch_market_snapshot(42530, include_orderbook=False)
    assert len(snap.history) == 2
    assert len(snap.recent_trades) == 1
    assert "近期成交1条" in snap.data_note

    # Search using CN->EN hints against cached marketplace ID index
    hits = client.search_items("AK-47 红线 久经沙场", limit=5)
    assert any(item.goods_id == 33952 for item in hits)

    # Search by direct URL
    url_hits = client.search_items("https://buff.163.com/goods/42530", limit=5)
    assert [i.goods_id for i in url_hits] == [42530]

    # Changing cookie clears cache
    client.set_cookie("")
    assert client.cookie == ""


@pytest.mark.live
def test_live_public_buff_fetch_and_forecast(tmp_storage: Storage) -> None:
    """Live integration test against public NetEase BUFF API (no login cookie required)."""
    client = BuffClient(storage=tmp_storage, min_interval_sec=0.5)
    snap = client.fetch_market_snapshot(42530, include_orderbook=True)

    assert snap.goods_id == 42530
    assert "蝴蝶刀" in snap.name_cn
    assert snap.is_live is True
    assert snap.price_source in ("buff_live", "waxpeer_live")
    assert snap.sell_min_price > 0
    assert snap.sell_num > 0
    if snap.price_source == "buff_live":
        assert snap.buy_max_price > 0
        assert snap.steam_price_cny is not None and snap.steam_price_cny > 0

    forecast = predict_3m_floor(snap)
    assert 0 < forecast.predicted_floor_90d <= forecast.predicted_median_90d <= forecast.predicted_high_90d
    assert len(forecast.daily_dates) == 90


def test_search_items_works_without_cookie_and_realtime_fallbacks(tmp_storage: Storage) -> None:
    now = int(time.time())
    # Seed a prior SQLite snapshot for offline fallback check
    from src.models import MarketSnapshot

    tmp_storage.save_snapshot(
        MarketSnapshot(
            goods_id=42961,
            name_cn="爪子刀（★）",
            sell_min_price=4380.0,
            buy_max_price=4200.0,
            sell_num=50,
            buy_num=15,
            steam_price_cny=5100.0,
            fetched_at=now - 3600,
            is_live=True,
            price_source="buff_live",
        )
    )

    # 1. Search returns official Chinese knife finishes even when BUFF returns Login Required
    def login_required_and_waxpeer(url: str, params: dict[str, Any] | None, headers: dict[str, str] | None) -> FakeResponse:
        if "waxpeer.com" in url:
            return FakeResponse(
                {
                    "success": True,
                    "items": [
                        {"name": "★ Butterfly Knife", "count": 14, "min": 800000, "steam_price": 950000}
                    ],
                }
            )
        if "open.er-api.com" in url:
            return FakeResponse({"result": "success", "rates": {"CNY": 7.0}})
        return FakeResponse({"code": "Login Required", "msg": "请先登录"})

    client = BuffClient(
        storage=tmp_storage,
        session=FakeSession(login_required_and_waxpeer),  # type: ignore[arg-type]
        min_interval_sec=0.0,
        backoff_base_sec=0.0,
    )
    hits = client.search_items("蝴蝶刀 渐变大理石", limit=10, enrich_live=True)
    assert hits
    assert all("渐变大理石" in item.name_cn for item in hits)

    # 2. BUFF gated -> automatic Waxpeer live fallback with FX conversion (800 USD * 7.0 = 5600 CNY)
    snap_wax = client.fetch_market_snapshot(42530, include_orderbook=False)
    assert snap_wax.is_live is True
    assert snap_wax.price_source == "waxpeer_live"
    assert snap_wax.sell_min_price == 5600.0
    assert snap_wax.steam_price_cny == 6650.0
    assert client.get_rate_limit_status()["last_price_source"] == "waxpeer_live"

    # 3. Item missing from Waxpeer & BUFF gated -> explicit sqlite_cache (is_live=False)
    snap_cache = client.fetch_market_snapshot(42961, include_orderbook=False)
    assert snap_cache.is_live is False
    assert snap_cache.price_source == "sqlite_cache"
    assert snap_cache.fetched_at == now - 3600
    assert snap_cache.live_error
    assert "离线缓存" in snap_cache.data_note
