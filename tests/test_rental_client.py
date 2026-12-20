"""Unit and integration tests for src/rental_client.py and BuffClient.fetch_rent_orders."""

from __future__ import annotations

import time
from typing import Any

import pytest

from src.buff_client import BuffClient
from src.models import ItemInfo
from src.rental_client import RentalClient, parse_buff_rent_orders
from src.storage import Storage


class _FakeResp:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.headers: dict[str, str] = {}
        self.text = ""

    def json(self) -> Any:
        return self._payload


class _FakeSession:
    def __init__(self, handler: Any) -> None:
        self.headers: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self._handler = handler

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> _FakeResp:
        del headers, timeout
        self.calls.append((url, params))
        return self._handler(url, params)


def test_parse_buff_rent_orders_success_and_honest_fallbacks() -> None:
    payload = {
        "code": "OK",
        "data": {
            "total_count": 13,
            "items": [
                {
                    "rent_order": {
                        "rent_unit_price": "5.20",
                        "security_price": "7300",
                        "min_rent_out_day": 8,
                        "rent_out_day": 15,
                    }
                },
                {
                    "rent_order": {
                        "rent_unit_price": "4.80",
                        "security_price": "7264",
                        "min_rent_out_day": 8,
                        "rent_out_day": 60,
                    }
                },
                {
                    "rent_order": {
                        "rent_unit_price": "4.95",
                        "security_price": "7100",
                        "min_rent_out_day": 30,
                        "rent_out_day": 90,
                    }
                },
            ],
        },
    }
    rec, msg = parse_buff_rent_orders(payload, 42530, "蝴蝶刀（★）", fetched_at=1700000000)
    assert rec is not None
    assert rec.goods_id == 42530
    assert rec.item_name_cn == "蝴蝶刀（★）"
    assert rec.daily_rent == 4.80
    assert rec.short_term_daily_rent == 4.80  # min_rent_out_day=8 <= 15
    assert rec.long_term_daily_rent == 4.80   # rent_out_day=60 >= 30
    assert rec.deposit == 7264.0
    assert rec.platform == "网易BUFF"
    assert rec.is_live is True
    assert "buff_rent_order" in rec.source_detail
    assert "13笔在租" in msg

    # Login Required & empty items return None with transparent Chinese reason
    rec_gated, msg_gated = parse_buff_rent_orders({"code": "Login Required"}, 42530)
    assert rec_gated is None
    assert "需要登录" in msg_gated

    rec_empty, msg_empty = parse_buff_rent_orders({"code": "OK", "data": {"total_count": 0, "items": []}}, 42530)
    assert rec_empty is None
    assert "暂无" in msg_empty

    rec_bad, _ = parse_buff_rent_orders(None, 42530)  # type: ignore[arg-type]
    assert rec_bad is None


def test_rental_client_caching_persistence_and_batch_gate_stop(tmp_storage: Storage) -> None:
    calls = {"count": 0}

    def handler(url: str, params: dict[str, Any] | None) -> _FakeResp:
        assert url.endswith("/api/market/goods/rent_order")
        calls["count"] += 1
        gid = int((params or {}).get("goods_id", 0))
        if gid == 42530:
            return _FakeResp(
                {
                    "code": "OK",
                    "data": {
                        "total_count": 3,
                        "items": [
                            {
                                "rent_order": {
                                    "rent_unit_price": "4.60",
                                    "security_price": "7000",
                                    "min_rent_out_day": 8,
                                    "rent_out_day": 90,
                                }
                            }
                        ],
                    },
                }
            )
        return _FakeResp({"code": "Login Required", "msg": "请先登录"})

    buff = BuffClient(
        storage=tmp_storage,
        session=_FakeSession(handler),  # type: ignore[arg-type]
        min_interval_sec=0.0,
        backoff_base_sec=0.0,
    )
    rclient = RentalClient(buff_client=buff, storage=tmp_storage)

    rec, msg = rclient.fetch_live_rental(42530, "蝴蝶刀（★）", save_to_storage=True)
    assert rec is not None and rec.record_id is not None
    assert rec.daily_rent == 4.60
    assert rec.is_live is True
    assert tmp_storage.get_latest_rental(42530) is not None
    assert calls["count"] == 1

    # Second call hits BuffClient rent_order cache
    rec_cached, _ = rclient.fetch_live_rental(42530, "蝴蝶刀（★）", save_to_storage=False)
    assert rec_cached is not None
    assert calls["count"] == 1

    # Batch stops early after encountering Login Required on item 2
    items = [
        ItemInfo(42530, "蝴蝶刀（★）", "★ Butterfly Knife", "匕首", True),
        ItemInfo(42961, "爪子刀（★）", "★ Karambit", "匕首", True),
        ItemInfo(43052, "M9 刺刀（★）", "★ M9 Bayonet", "匕首", True),
    ]
    batch = rclient.fetch_live_rentals(items, save_to_storage=False, force_refresh=True)
    assert batch[42530][0] is not None
    assert batch[42961][0] is None and "需要登录" in batch[42961][1]
    assert batch[43052][0] is None and "需要登录" in batch[43052][1]
    # Only 2 HTTP calls for force_refresh (42530 ok, 42961 gated -> 43052 skipped!)
    assert calls["count"] == 3


@pytest.mark.live
def test_live_buff_rent_order_fetch(tmp_storage: Storage) -> None:
    """Live probe of BUFF public rent_order endpoint (transparently allows gated outcome)."""
    buff = BuffClient(storage=tmp_storage, min_interval_sec=0.5)
    rclient = RentalClient(buff_client=buff, storage=tmp_storage)
    rec, msg = rclient.fetch_live_rental(42530, "蝴蝶刀（★）", save_to_storage=True)
    if rec is not None:
        assert rec.is_live is True
        assert rec.daily_rent > 0
        assert rec.platform == "网易BUFF"
    else:
        assert any(tok in msg for tok in ("需要登录", "限流", "暂无", "失败"))
