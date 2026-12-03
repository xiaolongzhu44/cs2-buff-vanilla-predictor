"""Shared data models for CS2 BUFF monitor and 3-month floor price predictor."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ItemInfo:
    """Metadata describing a CS2 item on NetEase BUFF."""

    goods_id: int
    name_cn: str
    name_en: str
    category: str
    is_vanilla: bool
    icon_url: str = ""


@dataclass
class PricePoint:
    """A single price observation at a Unix timestamp (seconds)."""

    timestamp: int
    price: float
    source: str = "buff"


@dataclass
class MarketSnapshot:
    """Real-time order-book snapshot and available price history for an item."""

    goods_id: int
    name_cn: str
    sell_min_price: float
    buy_max_price: float
    sell_num: int
    buy_num: int
    steam_price_cny: float | None
    fetched_at: int
    history: list[PricePoint] = field(default_factory=list)
    recent_trades: list[PricePoint] = field(default_factory=list)
    data_note: str = ""
    is_live: bool = True
    price_source: str = "buff_live"
    live_error: str = ""


@dataclass
class ForecastResult:
    """3-month (90-day) floor price forecast output."""

    goods_id: int
    current_price: float
    predicted_floor_90d: float
    predicted_median_90d: float
    predicted_high_90d: float
    expected_change_pct: float
    downside_risk_pct: float
    support_level: float
    confidence: str
    method_summary: str
    daily_dates: list[str] = field(default_factory=list)
    daily_floor: list[float] = field(default_factory=list)
    daily_median: list[float] = field(default_factory=list)
    daily_upper: list[float] = field(default_factory=list)
