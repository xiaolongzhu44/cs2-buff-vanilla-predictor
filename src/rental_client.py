"""Real-time CS2 item rental price client backed by NetEase BUFF public lease listings."""

from __future__ import annotations

import time
from typing import Any

from src.buff_client import BuffAPIError, BuffClient, _safe_float, _safe_int
from src.models import ItemInfo, RentalRecord
from src.storage import Storage


def parse_buff_rent_orders(
    payload: dict[str, Any],
    goods_id: int,
    item_name_cn: str = "",
    fetched_at: int | None = None,
) -> tuple[RentalRecord | None, str]:
    """Parse `/api/market/goods/rent_order` JSON into a live RentalRecord or transparent reason."""
    if not isinstance(payload, dict):
        return None, "BUFF出租接口返回格式异常"

    code = str(payload.get("code", ""))
    if code == "Login Required":
        return None, "BUFF出租接口当前需要登录或匿名限流，请配置Cookie或稍后重试"
    if code != "OK":
        msg = str(payload.get("msg", "") or code or "未知错误")
        return None, f"BUFF出租接口返回异常：{msg}"

    data = payload.get("data") or {}
    items = data.get("items") or []
    total_count = _safe_int(data.get("total_count"), len(items))
    if not items:
        return None, "网易BUFF当前暂无该饰品的在租挂单"

    parsed_rows: list[tuple[float, float, int, int]] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        ro = raw.get("rent_order")
        if not isinstance(ro, dict):
            ro = raw
        unit_price = _safe_float(ro.get("rent_unit_price"), 0.0)
        if unit_price <= 0:
            continue
        deposit = max(0.0, _safe_float(ro.get("security_price"), 0.0))
        max_day = max(0, _safe_int(ro.get("rent_out_day"), 0))
        min_day = max(0, _safe_int(ro.get("min_rent_out_day"), 0))
        parsed_rows.append((unit_price, deposit, min_day, max_day))

    if not parsed_rows:
        return None, "网易BUFF在租挂单中未解析到有效日租金"

    # Sort cheapest daily rent first, then lowest deposit
    parsed_rows.sort(key=lambda r: (r[0], r[1]))
    min_daily, best_deposit, _, _ = parsed_rows[0]

    short_prices = [
        p
        for p, _, min_d, max_d in parsed_rows
        if (0 < min_d <= 15) or (0 < max_d <= 15)
    ]
    long_prices = [p for p, _, _, max_d in parsed_rows if max_d >= 30]

    short_term = round(min(short_prices), 2) if short_prices else None
    long_term = round(min(long_prices), 2) if long_prices else None

    min_days_all = [d for _, _, d, _ in parsed_rows if d > 0]
    max_days_all = [d for _, _, _, d in parsed_rows if d > 0]
    day_span = ""
    if min_days_all and max_days_all:
        day_span = f"，租期{min(min_days_all)}~{max(max_days_all)}天"

    resolved_name = item_name_cn.strip() or f"BUFF#{goods_id}"
    ts = int(fetched_at) if fetched_at is not None else int(time.time())
    record = RentalRecord(
        goods_id=int(goods_id),
        item_name_cn=resolved_name,
        daily_rent=round(min_daily, 2),
        recorded_at=ts,
        short_term_daily_rent=short_term,
        long_term_daily_rent=long_term,
        deposit=round(best_deposit, 2),
        platform="网易BUFF",
        note=f"BUFF实盘在租{max(total_count, len(parsed_rows))}笔{day_span}",
        is_live=True,
        source_detail=f"buff_rent_order(total={max(total_count, len(parsed_rows))})",
    )
    msg = (
        f"已实时获取网易BUFF出租行情：{max(total_count, len(parsed_rows))}笔在租，"
        f"最低¥{record.daily_rent:.2f}/天（押金¥{record.deposit:,.0f}）"
    )
    return record, msg


class RentalClient:
    """Real-time rental fetcher built on BuffClient with honest auth/empty fallbacks."""

    def __init__(
        self,
        buff_client: BuffClient,
        storage: Storage | None = None,
    ) -> None:
        self.buff_client = buff_client
        self.storage = storage if storage is not None else buff_client.storage

    def fetch_live_rental(
        self,
        goods_id: int,
        item_name_cn: str = "",
        market_hash_name: str = "",
        save_to_storage: bool = True,
        force_refresh: bool = False,
    ) -> tuple[RentalRecord | None, str]:
        """Fetch live rental pricing from BUFF `/api/market/goods/rent_order`."""
        del market_hash_name  # Reserved for future multi-platform sources
        resolved_name = item_name_cn.strip()
        if not resolved_name:
            meta = self.buff_client.resolve_item_metadata(goods_id)
            if meta is not None:
                resolved_name = meta.name_cn

        try:
            payload = self.buff_client.fetch_rent_orders(goods_id, force_refresh=force_refresh)
        except BuffAPIError as exc:
            return None, f"实时获取租金失败：{exc}"

        record, message = parse_buff_rent_orders(
            payload=payload,
            goods_id=goods_id,
            item_name_cn=resolved_name,
        )
        if record is None:
            return None, message

        if save_to_storage and self.storage is not None:
            record = self.storage.add_rental_record(record)
        return record, message

    def fetch_live_rentals(
        self,
        items: list[ItemInfo],
        save_to_storage: bool = True,
        force_refresh: bool = False,
        progress_callback: Any = None,
    ) -> dict[int, tuple[RentalRecord | None, str]]:
        """Batch-fetch live BUFF rental quotes for `items`, stopping early if auth-gated."""
        results: dict[int, tuple[RentalRecord | None, str]] = {}
        total = len(items)
        gate_reason: str | None = None

        for idx, item in enumerate(items, start=1):
            if gate_reason is not None:
                results[item.goods_id] = (None, gate_reason)
                if progress_callback is not None:
                    progress_callback(idx, total, item, None, gate_reason)
                continue

            rec, msg = self.fetch_live_rental(
                goods_id=item.goods_id,
                item_name_cn=item.name_cn,
                market_hash_name=item.name_en,
                save_to_storage=save_to_storage,
                force_refresh=force_refresh,
            )
            results[item.goods_id] = (rec, msg)
            if rec is None and ("需要登录" in msg or "限流" in msg or "429" in msg):
                gate_reason = msg
            if progress_callback is not None:
                progress_callback(idx, total, item, rec, msg)

        return results
